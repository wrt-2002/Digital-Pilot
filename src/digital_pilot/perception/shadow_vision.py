from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from digital_pilot import behavior
from digital_pilot.perception.modules import PerceptualSceneBuilder
from digital_pilot.perception.timed_vision import (
    ObservationFailure,
    TimedVisionModule,
    VisualObservation,
)
from digital_pilot.simulator.xpc import XpcConnectionError
from digital_pilot.telemetry import TelemetryEvent, TelemetrySink
from digital_pilot.types import AircraftStateSnapshot

_XPC_WAIT_TIMEOUT_S = 2.0


@dataclass(frozen=True)
class ShadowVisualDelivery:
    observation: VisualObservation
    received_at_ms: float
    event_id: str


class ShadowVisualAttention:
    """Drive timed vision during the read-only checklist's instrument observation."""

    def __init__(
        self,
        vision: TimedVisionModule,
        scene_builder: PerceptualSceneBuilder,
        telemetry: TelemetrySink,
        run_id: str,
        poll_interval_s: float,
        read_snapshot: Callable[[], Awaitable[AircraftStateSnapshot]] | None,
    ) -> None:
        self.vision = vision
        self.scene_builder = scene_builder
        self.telemetry = telemetry
        self.run_id = run_id
        self.poll_interval_s = poll_interval_s
        self.read_snapshot = read_snapshot
        self._previous_snapshot: AircraftStateSnapshot | None = None
        self._request_event: TelemetryEvent | None = None

    async def start(self, object_id: str, snapshot: AircraftStateSnapshot) -> int:
        if self._request_event is not None:
            raise RuntimeError("A shadow visual request is already pending delivery")
        failure: ObservationFailure | None = None
        if self.read_snapshot is not None:
            try:
                snapshot = await asyncio.wait_for(self.read_snapshot(), _XPC_WAIT_TIMEOUT_S)
            except TimeoutError:
                failure = "wait_timeout"
            except (ValueError, XpcConnectionError):
                failure = "sample_invalid"
            else:
                failure = self._accept_xpc_snapshot(snapshot)
        else:
            self._ingest(snapshot, self.vision.now_ms)

        request_id = self.vision.request(object_id)
        if recorder := behavior.current():
            recorder.vision(
                "shadow_timed_vision", "request", request_id, self.vision.now_ms,
                {"object_id": object_id, "mode": self.vision.mode,
                 "initial_fixation": self.vision.fixation},
            )
        event = TelemetryEvent(
            run_id=self.run_id,
            event_type="vision.request",
            module="vision",
            payload={
                "request_id": request_id,
                "object_id": object_id,
                "mode": self.vision.mode,
                "initial_fixation": self.vision.fixation,
                "requested_at_ms": self.vision.now_ms,
                "duration_ms": 0.0,
            },
        )
        self.telemetry.emit(event)
        self._request_event = event
        if failure is not None:
            self.vision.cancel(request_id, failure)
        return request_id

    async def wait_for_result(self, request_id: int) -> ShadowVisualDelivery:
        request = self._request_event
        if request is None or request.payload["request_id"] != request_id:
            raise ValueError("No matching shadow visual request")
        result = self.vision.take_result(request_id)
        if result is None:
            if self.read_snapshot is None:
                while result is None:
                    self.vision.advance_to(self.vision.next_event_ms)
                    result = self.vision.take_result(request_id)
            else:
                try:
                    result = await self._wait_online(request_id)
                except asyncio.CancelledError:
                    self.vision.cancel(request_id)
                    cancelled = self.vision.take_result(request_id)
                    assert cancelled is not None
                    self._publish_result(cancelled, request)
                    raise
        return self._publish_result(result, request)

    def _publish_result(
        self, result: VisualObservation, request: TelemetryEvent
    ) -> ShadowVisualDelivery:
        received_at_ms = self.vision.now_ms
        if recorder := behavior.current():
            recorder.vision(
                "shadow_timed_vision", "delivery", result.request_id, result.finished_at_ms,
                {
                    "status": result.failure or "delivered",
                    "status_detail": result.failure or "delivered",
                    "evidence": {result.object_id: result.object.value} if result.object else None,
                    "observed_sample_sequence": result.sample_sequence,
                    "observed_sample_at_ms": result.sample_at_ms,
                    "received_at_model_ms": received_at_ms,
                },
            )
        event = TelemetryEvent(
            run_id=self.run_id,
            event_type="perception.attend",
            module="vision",
            payload={
                "mode": self.vision.mode,
                "request_id": result.request_id,
                "requested_object": result.object_id,
                "found": result.object is not None,
                "value": result.object.value if result.object is not None else None,
                "failure": result.failure,
                "requested_at_ms": result.requested_at_ms,
                "finished_at_ms": result.finished_at_ms,
                "received_at_ms": received_at_ms,
                "processing_lag_ms": received_at_ms - result.finished_at_ms,
                "snapshot_sequence": result.sample_sequence,
                "sample_at_ms": result.sample_at_ms,
                "duration_ms": result.finished_at_ms - result.requested_at_ms,
            },
            causes=(request.event_id,),
        )
        self.telemetry.emit(event)
        self._request_event = None
        return ShadowVisualDelivery(result, received_at_ms, event.event_id)

    async def _wait_online(self, request_id: int) -> VisualObservation:
        assert self.read_snapshot is not None
        try:
            async with asyncio.timeout(_XPC_WAIT_TIMEOUT_S):
                while True:
                    await asyncio.sleep(self.poll_interval_s)
                    snapshot = await self.read_snapshot()
                    failure = self._accept_xpc_snapshot(snapshot)
                    if failure is not None:
                        self.vision.cancel(request_id, failure)
                    if (result := self.vision.take_result(request_id)) is not None:
                        return result
        except TimeoutError:
            self.vision.cancel(request_id, "wait_timeout")
        except (ValueError, XpcConnectionError):
            self.vision.cancel(request_id, "sample_invalid")
        result = self.vision.take_result(request_id)
        assert result is not None
        return result

    def _accept_xpc_snapshot(self, snapshot: AircraftStateSnapshot) -> ObservationFailure | None:
        behavior.frame(snapshot)
        sim_time_s = snapshot.simulator_time_s
        if sim_time_s is None or "simulator.time_s" in snapshot.stale_signals:
            return "simulator_clock_unavailable"
        previous = self._previous_snapshot
        self._previous_snapshot = snapshot
        previous_time_s = previous.simulator_time_s if previous is not None else sim_time_s
        assert previous_time_s is not None
        if sim_time_s < previous_time_s:
            return "simulator_clock_regressed"
        if snapshot.signals.get("simulator.paused") is True:
            return None
        # A polling interval that straddles a pause boundary has no known active duration.
        elapsed_ms = (
            0.0
            if previous is not None and previous.signals.get("simulator.paused") is True
            else (sim_time_s - previous_time_s) * 1000.0
        )
        self._ingest(snapshot, self.vision.now_ms + elapsed_ms)
        return None

    def _ingest(self, snapshot: AircraftStateSnapshot, at_ms: float) -> None:
        self.vision.ingest_scene(self.scene_builder.build(snapshot), at_ms, snapshot.stale_signals)
