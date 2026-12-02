from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from digital_pilot.full_mission import MissionGuidance, MissionPhaseState
from digital_pilot.perception.timed_vision import (
    TimedVisionMode,
    TimedVisionModule,
    VisionTimingConfig,
    VisualObservation,
)
from digital_pilot.types import (
    AircraftStateSnapshot,
    FrozenModel,
    PerceptualObject,
    PerceptualScene,
)
from digital_pilot.types import SemanticCategory as Category

IAS = "c172.airspeed_indicator"
ATTITUDE = "c172.attitude_indicator"
HEADING = "c172.heading_indicator"
OIL = "c172.oil_pressure_gauge"
OIL_SIGNAL = "engine.oil_pressure_psi"
DISPLAY_DATAREFS = {
    "vision.ias_kt": "sim/cockpit2/gauges/indicators/airspeed_kts_pilot",
    "vision.pitch_deg": "sim/cockpit2/gauges/indicators/pitch_vacuum_deg_pilot",
    "vision.roll_deg": "sim/cockpit2/gauges/indicators/roll_vacuum_deg_pilot",
    "vision.heading_deg": "sim/cockpit2/gauges/indicators/heading_vacuum_deg_mag_pilot",
}
SCAN_MS = 500.0
RULE_MS = 50.0
DEVIATION_KT = 10.0
MAX_ACTIVE_GAP_MS = 1000.0
MONITOR_PHASES = frozenset(
    {
        "INITIAL_CLIMB",
        "CLIMB",
        "LEVEL_OFF",
        "CRUISE",
        "RETURN",
        "DESCENT",
        "APPROACH",
        "GO_AROUND",
    }
)
REQUIRED_PHASES = ("TAKEOFF_ROLL", "CLIMB", "RETURN", "APPROACH", "TOUCHDOWN", "ROLLOUT")


class MissionVisionFrame(FrozenModel):
    sequence: int
    simulator_time_s: float | None
    received_at: datetime
    phase: MissionPhaseState
    waypoint_id: str | None = None
    target_ias_kt: float
    paused: bool
    ias_kt: float | None = None
    pitch_deg: float | None = None
    roll_deg: float | None = None
    heading_deg: float | None = None
    oil_psi: float | None = None

    @property
    def displayed_ias_kt(self) -> float | None:
        # The Laminar steam-gauge OBJ uses the zero position for negative IAS.
        return max(0.0, self.ias_kt) if self.ias_kt is not None else None

    @classmethod
    def from_snapshot(
        cls, snapshot: AircraftStateSnapshot, guidance: MissionGuidance
    ) -> MissionVisionFrame:
        def number(signal: str) -> float | None:
            value = snapshot.signals.get(signal)
            if (
                isinstance(value, int | float)
                and not isinstance(value, bool)
                and math.isfinite(value)
                and signal not in snapshot.stale_signals
            ):
                return float(value)
            return None

        return cls(
            sequence=snapshot.sequence,
            simulator_time_s=snapshot.simulator_time_s,
            received_at=snapshot.timestamp,
            phase=guidance.phase,
            waypoint_id=guidance.route_waypoint_id,
            target_ias_kt=guidance.target_airspeed_kt,
            paused=snapshot.signals.get("simulator.paused") is True,
            ias_kt=number("vision.ias_kt"),
            pitch_deg=number("vision.pitch_deg"),
            roll_deg=number("vision.roll_deg"),
            heading_deg=number("vision.heading_deg"),
            oil_psi=number(OIL_SIGNAL),
        )

    def scene(self) -> PerceptualScene:
        return PerceptualScene(
            timestamp=self.received_at,
            snapshot_sequence=self.sequence,
            objects=tuple(
                PerceptualObject(
                    object_id=target, category=Category.COCKPIT_INSTRUMENT, value=value
                )
                for target, value in (
                    (IAS, self.displayed_ias_kt),
                    (ATTITUDE, self.pitch_deg),
                    (HEADING, self.heading_deg),
                    (OIL, self.oil_psi),
                )
            ),
        )


class MissionVisionClock:
    def __init__(self) -> None:
        self._active_us = 0
        self.previous: MissionVisionFrame | None = None

    @property
    def ms(self) -> float:
        return self._active_us / 1000.0

    def advance(self, frame: MissionVisionFrame) -> bool:
        """Return whether the new sample follows a gap in the active recording."""
        current = frame.simulator_time_s
        if current is None or not math.isfinite(current):
            raise ValueError("Missing mission vision simulator time")
        gap = False
        if self.previous is not None:
            previous_time = self.previous.simulator_time_s
            assert previous_time is not None
            if frame.sequence <= self.previous.sequence or current < previous_time:
                raise ValueError("Mission vision samples or clock are out of order")
            if not self.previous.paused and not frame.paused:
                # Normalize source times before differencing to keep exact slot boundaries stable.
                elapsed_us = round(current * 1_000_000) - round(previous_time * 1_000_000)
                self._active_us += elapsed_us
                gap = elapsed_us > MAX_ACTIVE_GAP_MS * 1000.0
        self.previous = frame
        return gap


def _scan(phase: MissionPhaseState) -> tuple[str, ...]:
    if phase in {"PREFLIGHT", "ENGINE_START", "BEFORE_TAKEOFF"}:
        return OIL, IAS, HEADING
    if phase == "FLARE":
        return ATTITUDE, IAS, HEADING
    if phase in {"TOUCHDOWN", "ROLLOUT", "STOP"}:
        return HEADING, IAS
    if phase in MONITOR_PHASES or phase in {"TAKEOFF_ROLL", "ROTATE"}:
        return IAS, ATTITUDE, HEADING
    return ()


@dataclass(frozen=True)
class _Request:
    request_id: int
    slot: int
    target: str
    fixation: str
    parent: _Evidence | None = None


@dataclass(frozen=True)
class _Evidence:
    request: _Request
    observation: VisualObservation
    target_ias_kt: float


class MissionVisionMonitor:
    """Passive observation and IAS recheck, shared by the live recorder and replay."""

    def __init__(
        self, config: VisionTimingConfig, mode: TimedVisionMode, *, recheck: bool,
        trace_judgments: bool = False,
    ) -> None:
        self.vision = TimedVisionModule(config, mode)
        self.mode = mode
        self.recheck = recheck
        self.trace_judgments = trace_judgments
        self.clock = MissionVisionClock()
        self.frame: MissionVisionFrame | None = None
        self.visit = 0
        self.slot = 0
        self.scan_due = math.inf
        self.targets: tuple[str, ...] = ()
        self.pending: _Request | None = None
        self.queued_recheck: _Evidence | None = None
        self.rules: list[tuple[float, _Evidence]] = []
        self.events: list[dict[str, Any]] = []

    def feed(self, frame: MissionVisionFrame) -> list[dict[str, Any]]:
        gap = self.clock.advance(frame)
        if frame.paused:
            return []
        at_ms = self.clock.ms
        if gap:
            self._end_segment(self.vision.now_ms)
        else:
            due = self._next_event()
            while due < at_ms:
                self.vision.advance_to(due)
                self._process(due)
                due = self._next_event()
        if gap or self.frame is None or self.frame.phase != frame.phase:
            self._end_segment(at_ms)
            self.visit += 1
            self.slot = 0
            self.targets = _scan(frame.phase)
            self.scan_due = at_ms if self.targets else math.inf
        self.frame = frame
        self.vision.ingest_scene(frame.scene(), at_ms)
        self._process(at_ms)
        return self._drain()

    def finish(self) -> list[dict[str, Any]]:
        self._end_segment(self.clock.ms)
        self.scan_due = math.inf
        return self._drain()

    def _drain(self) -> list[dict[str, Any]]:
        events, self.events = self.events, []
        return events

    def _end_segment(self, at_ms: float) -> None:
        self.vision.advance_before(at_ms)
        if self.pending is not None:
            self.vision.cancel(self.pending.request_id)
            self._take_delivery()
        if self.trace_judgments:
            for _, evidence in self.rules:
                self._record(
                    "judgment_cancel", at_ms, **self._context(evidence.request),
                    status="interrupted", reason="vision_segment_ended",
                )
        self.rules.clear()
        self.queued_recheck = None

    def _next_event(self) -> float:
        rule_due = self.rules[0][0] if self.rules else math.inf
        return min(self.vision.next_event_ms, self.scan_due, rule_due)

    def _process(self, at_ms: float) -> None:
        self._take_delivery()
        while self.rules and self.rules[0][0] <= at_ms:
            due, evidence = self.rules.pop(0)
            self._judge(due, evidence)
        if (
            self.pending is None
            and self.queued_recheck is not None
            and self.frame is not None
            and self.queued_recheck.observation.sample_sequence is not None
            and self.frame.sequence > self.queued_recheck.observation.sample_sequence
        ):
            evidence, self.queued_recheck = self.queued_recheck, None
            self._request(IAS, evidence)
        if self.scan_due <= at_ms:
            target = self.targets[self.slot % len(self.targets)]
            if self.pending is None and self.queued_recheck is None:
                self._request(target)
            else:
                self._record("scan_skipped", self.scan_due, slot=self.slot, object_id=target)
            self.slot += 1
            self.scan_due += SCAN_MS

    def _request(self, target: str, parent: _Evidence | None = None) -> None:
        request = _Request(
            self.vision.request(target), self.slot, target, self.vision.fixation, parent
        )
        self.pending = request
        self._record("request", self.vision.now_ms, **self._context(request))
        self._take_delivery()

    @staticmethod
    def _context(request: _Request) -> dict[str, Any]:
        return {
            "request_id": request.request_id,
            "slot": request.slot,
            "object_id": request.target,
            "initial_fixation": request.fixation,
            "parent_request_id": request.parent.request.request_id if request.parent else None,
        }

    def _take_delivery(self) -> None:
        request = self.pending
        if request is None or (observation := self.vision.take_result(request.request_id)) is None:
            return
        self.pending = None
        self._record(
            "observation",
            observation.finished_at_ms,
            **self._context(request),
            requested_at_ms=observation.requested_at_ms,
            sample_at_ms=observation.sample_at_ms,
            sample_sequence=observation.sample_sequence,
            value=observation.object.value if observation.object else None,
            failure=observation.failure,
        )
        if observation.object is None or self.frame is None:
            return
        # The environment is advanced only after all earlier events have been drained.
        assert observation.sample_sequence == self.frame.sequence
        self._record(
            "consume",
            observation.finished_at_ms,
            **self._context(request),
            sample_sequence=observation.sample_sequence,
            value=observation.object.value,
        )
        if self.recheck and request.target == IAS and self.frame.phase in MONITOR_PHASES:
            self.rules.append(
                (
                    observation.finished_at_ms + RULE_MS,
                    _Evidence(request, observation, self.frame.target_ias_kt),
                )
            )
            if self.trace_judgments:
                self._record(
                    "judgment_start", observation.finished_at_ms, **self._context(request),
                    sample_at_ms=observation.sample_at_ms,
                    sample_sequence=observation.sample_sequence,
                    ias_kt=observation.object.value, target_ias_kt=self.frame.target_ias_kt,
                )

    def _judge(self, at_ms: float, evidence: _Evidence) -> None:
        observation = evidence.observation
        parent = evidence.request.parent
        assert observation.object is not None and observation.sample_at_ms is not None
        assert observation.sample_sequence is not None
        deviation = abs(observation.object.value - evidence.target_ias_kt) >= DEVIATION_KT
        if at_ms - observation.sample_at_ms > self.vision.config.max_sample_age_ms:
            status = "sample_expired"
        elif parent is not None:
            assert parent.observation.sample_sequence is not None
            if observation.sample_sequence <= parent.observation.sample_sequence:
                status = "no_fresh_sample"
            else:
                status = "confirmed" if deviation else "cleared"
        else:
            status = "detected" if deviation else "within_tolerance"
        self._record(
            "decision",
            at_ms,
            **self._context(evidence.request),
            status=status,
            sample_at_ms=observation.sample_at_ms,
            sample_sequence=observation.sample_sequence,
            ias_kt=observation.object.value,
            target_ias_kt=evidence.target_ias_kt,
        )
        if status == "detected":
            self.queued_recheck = evidence

    def _record(self, kind: str, at_ms: float, **fields: Any) -> None:
        assert self.frame is not None
        self.events.append(
            {
                "event": kind,
                "mode": self.mode,
                "phase": self.frame.phase.value,
                "visit": self.visit,
                "at_ms": at_ms,
                "received_at_ms": self.clock.ms,
                **fields,
            }
        )


def example_frames() -> list[MissionVisionFrame]:
    """Continuous engineering fixture with sustained and transient IAS deviations."""
    phases = (
        "BEFORE_TAKEOFF",
        "TAKEOFF_ROLL",
        "ROTATE",
        "INITIAL_CLIMB",
        "CLIMB",
        "LEVEL_OFF",
        "CRUISE",
        "RETURN",
        "DESCENT",
        "APPROACH",
        "FLARE",
        "TOUCHDOWN",
        "ROLLOUT",
        "COMPLETE",
    )
    frames = []
    for phase_index, phase in enumerate(phases):
        for tick in range(60):
            sequence = phase_index * 60 + tick
            target = 70.0 if phase in MONITOR_PHASES else 55.0
            offset = (
                14.0
                if phase in {"CLIMB", "APPROACH"} and 12 <= tick < 40
                else 14.0
                if phase == "RETURN" and 14 <= tick < 16
                else 0.0
            )
            if phase == "DESCENT" and 15 <= tick < 17:
                offset = 14.0
            frames.append(
                MissionVisionFrame(
                    sequence=sequence,
                    simulator_time_s=sequence / 10.0,
                    received_at=datetime.fromtimestamp(sequence / 10.0, UTC),
                    phase=MissionPhaseState(phase),
                    target_ias_kt=target,
                    paused=False,
                    ias_kt=target + offset,
                    pitch_deg=4.0,
                    roll_deg=12.0 if phase == "RETURN" else 0.0,
                    heading_deg=84.0,
                    oil_psi=55.0,
                )
            )
    return frames
