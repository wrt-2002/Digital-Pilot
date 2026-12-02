from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from queue import Full, Queue
from threading import Thread
from types import TracebackType
from typing import Any

from digital_pilot import behavior
from digital_pilot.full_mission import FullMissionResult, MissionGuidance
from digital_pilot.perception.mission_vision import MissionVisionFrame, MissionVisionMonitor
from digital_pilot.perception.timed_vision import TimedVisionMode, VisionTimingConfig
from digital_pilot.types import AircraftStateSnapshot


class MissionVisionRecorder:
    """A bounded, nonblocking observer for the existing simulator flight task."""

    def __init__(
        self,
        directory: Path,
        config: VisionTimingConfig,
        mode: TimedVisionMode,
        *,
        provenance: dict[str, Any],
    ) -> None:
        self.directory = directory
        self.monitor = MissionVisionMonitor(config, mode, recheck=True)
        self.provenance = provenance
        self.queue: Queue[
            tuple[AircraftStateSnapshot, MissionGuidance, behavior.FrameTime | None, int | None]
            | None
        ] = Queue(256)
        self.thread = Thread(target=self._write, name="mission-vision")
        self.frames = 0
        self.dropped = 0
        self.error: str | None = None
        self.outcome: FullMissionResult | None = None
        self.behavior: behavior.BehaviorRecorder | None = None

    def __enter__(self) -> MissionVisionRecorder:
        self.directory.mkdir(parents=True, exist_ok=False)
        self.behavior = behavior.current()
        self.monitor.trace_judgments = self.behavior is not None
        self.thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        while self.thread.is_alive():
            try:
                self.queue.put(None, timeout=0.1)
                break
            except Full:
                continue
        self.thread.join()
        if self.behavior is not None and (self.dropped or self.error):
            self.behavior.note(
                "capture_issue", "mission_vision",
                {"dropped_frames": self.dropped, "error": self.error},
            )
        (self.directory / "capture.json").write_text(
            json.dumps(
                {
                    **self.provenance,
                    "source": "xplane",
                    "mode": self.monitor.mode,
                    "frames": self.frames,
                    "dropped_frames": self.dropped,
                    "capture_error": self.error,
                    "result": self.outcome.model_dump(mode="json") if self.outcome else None,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    def record(self, snapshot: AircraftStateSnapshot, guidance: MissionGuidance) -> None:
        frame_time = self.behavior.frame_time if self.behavior else None
        phase = self.behavior.phase if self.behavior else None
        try:
            self.queue.put_nowait(
                (snapshot, guidance, frame_time, phase.identifier if phase else None)
            )
        except Full:
            self.dropped += 1

    def _write(self) -> None:
        try:
            with (
                (self.directory / "frames.jsonl").open("x", encoding="utf-8") as frames,
                (self.directory / "live_events.jsonl").open("x", encoding="utf-8") as events,
            ):
                frame_time = None
                prior_phase_id = None
                while (sample := self.queue.get()) is not None:
                    snapshot, guidance, frame_time, phase_id = sample
                    frame = MissionVisionFrame.from_snapshot(snapshot, guidance)
                    frames.write(frame.model_dump_json() + "\n")
                    self.frames += 1
                    for event in self.monitor.feed(frame):
                        event["processing_frame_received_at"] = frame.received_at.isoformat()
                        event["processed_at"] = datetime.now(UTC).isoformat()
                        if event["event"] not in {"judgment_start", "judgment_cancel"}:
                            events.write(json.dumps(event, allow_nan=False) + "\n")
                        visit_id = (
                            phase_id if event["phase"] == frame.phase.value else prior_phase_id
                        )
                        self._record_behavior(event, frame_time, visit_id)
                    prior_phase_id = phase_id
                for event in self.monitor.finish():
                    if event["event"] != "judgment_cancel":
                        events.write(json.dumps(event, allow_nan=False) + "\n")
                    self._record_behavior(event, frame_time, prior_phase_id)
        except Exception as exc:
            # Collection errors invalidate this evidence without changing the flight task.
            self.error = f"{type(exc).__name__}: {exc}"

    def _record_behavior(
        self, event: dict[str, Any], frame_time: behavior.FrameTime | None, phase_id: int | None,
    ) -> None:
        recorder = self.behavior
        if recorder is None:
            return
        payload = {
            **event,
            "mode": self.monitor.mode,
            "observed_sample_sequence": event.get("sample_sequence"),
            "observed_sample_at_ms": event.get("sample_at_ms"),
        }
        if event["event"] in {"decision", "consume", "observation", "judgment_start"}:
            value = event.get("ias_kt", event.get("value"))
            payload["evidence"] = {event["object_id"]: value} if value is not None else None
        if event["event"] == "decision":
            payload["decision"] = event["status"]
        if event["event"] in {"decision", "judgment_start", "judgment_cancel"}:
            payload["rule_id"] = "mission_visual.ias_deviation_recheck"
        if event["event"] == "observation":
            payload["status"] = event.get("failure") or "delivered"
        if (request_id := event.get("request_id")) is not None:
            edge = "delivery" if event["event"] == "observation" else event["event"]
            recorder.vision(
                "mission_visual_monitor", edge, request_id, event.get("at_ms"), payload,
                frame=frame_time, phase_id=phase_id,
            )
        else:
            recorder.note("cognition", f"vision.{event['event']}", payload,
                          frame=frame_time, phase_id=phase_id)
