from __future__ import annotations

import asyncio
import csv
import json
from pathlib import Path
from threading import Event

import pytest

from digital_pilot import behavior
from digital_pilot.behavior_export import export_behavior
from digital_pilot.runtime import DigitalPilotRuntime
from digital_pilot.types import AircraftStateSnapshot

ROOT = Path(__file__).resolve().parents[1]


def _table(directory: Path, name: str) -> list[dict[str, str]]:
    with (directory / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _frame(sequence: int, clock: float | None, *, paused: bool = False) -> AircraftStateSnapshot:
    return AircraftStateSnapshot(
        sequence=sequence, simulator_time_s=clock, aircraft_id="fixture",
        signals={"simulator.paused": paused}, source="fixture",
    )


def _semantic(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _semantic(item) for key, item in value.items()
            if key not in {"action_id", "command_id", "created_at", "source_command_id"}
        }
    if isinstance(value, list):
        return [_semantic(item) for item in value]
    return value


def test_phase_reentry_clock_segments_and_offline_export(tmp_path: Path) -> None:
    with behavior.capture(tmp_path, "run", "fixture") as capture:
        assert capture is not None
        behavior.frame(_frame(1, 10))
        behavior.phase("APPROACH")
        with behavior.span("task", "checklist", task_kind="subtask"):
            behavior.frame(_frame(2, 11))
            behavior.frame(_frame(3, 12, paused=True))
            behavior.frame(_frame(4, 14))
            behavior.frame(_frame(5, 15))
        behavior.phase("GO_AROUND")
        behavior.frame(_frame(6, None))
        behavior.frame(_frame(7, 4))
        behavior.phase("APPROACH")
        behavior.frame(_frame(8, 2))
        behavior.annotation(run_status="PASS")

    directory = capture.directory
    tasks = _table(directory, "tasks.csv")
    visits = [row for row in tasks if row["name"] == "APPROACH"]
    assert len(visits) == 2 and visits[0]["phase_id"] != visits[1]["phase_id"]
    assert visits[0]["duration_active_sim_s"] == "2.0"
    assert visits[1]["duration_active_sim_s"] == ""
    assert visits[1]["end_clock_status"] == "regressed"
    assert next(row for row in tasks if row["name"] == "fixture")["parent_id"] == ""
    assert export_behavior(directory)["issues"] == {}
    assert _table(directory, "tasks.csv") == tasks


@pytest.mark.asyncio
async def test_action_send_hold_release_and_failed_readback_have_distinct_times(
    tmp_path: Path,
) -> None:
    with behavior.capture(tmp_path, "run", "fixture") as capture:
        assert capture is not None
        behavior.phase("BEFORE_TAKEOFF")
        with behavior.span("discrete", "starter", action_id="starter", target=1):
            for operation in ("begin", "end"):
                with behavior.transmission("discrete", "starter", None, operation):
                    await asyncio.to_thread(behavior.packet_sent)
            behavior.point("detail", "readback", actual=0)
        with pytest.raises(OSError, match="readback"):
            with behavior.span("discrete", "starter", action_id="starter", target=1):
                with behavior.transmission("discrete", "starter", None, "once"):
                    await asyncio.to_thread(behavior.packet_sent)
                raise OSError("readback")
        behavior.annotation(run_status="PASS")

    success, failed = _table(capture.directory, "discrete_actions.csv")
    assert success["attempt"] == "1" and failed["attempt"] == "2"
    assert success["sent"] == "True" and failed["sent"] == "True"
    stamps = [int(success[field]) for field in (
        "start_monotonic_ns", "hold_begin_ns", "hold_end_ns", "readback_ns", "end_monotonic_ns",
    )]
    assert stamps == sorted(stamps)
    assert failed["status"] == "failed" and failed["readback_ns"] == ""


def test_full_queue_drops_evidence_and_marks_capture_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_write = behavior.BehaviorRecorder._write_events
    release = Event()

    def slow_write(recorder: behavior.BehaviorRecorder) -> None:
        assert release.wait(3)
        real_write(recorder)

    monkeypatch.setattr(behavior.BehaviorRecorder, "_write_events", slow_write)
    with behavior.capture(tmp_path, "run", "fixture", queue_size=2) as capture:
        assert capture is not None
        try:
            for index in range(20):
                behavior.point("cognition", "decision", decision=index)
        finally:
            release.set()
        behavior.annotation(run_status="PASS")

    summary = json.loads((capture.directory / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "incomplete"
    assert summary["dropped_by_category"]["cognition"] >= 19


def test_nested_long_run_paths_are_recorded_and_exported(tmp_path: Path) -> None:
    long_root = tmp_path / ("long-suite-name-" * 6) / ("long-scenario-name-" * 5)
    with behavior.capture(long_root, "run", "fixture") as capture:
        assert capture is not None
        behavior.point("cognition", "observed")
        behavior.annotation(run_status="PASS")
    directory = behavior._io_path(capture.directory)
    summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "complete"
    assert export_behavior(capture.directory)["rows_by_table"]["cognition.csv"] == 1


def test_disk_failure_does_not_escape_and_unfinished_events_are_recoverable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_write = behavior.BehaviorRecorder._write_events

    def broken_write(recorder: behavior.BehaviorRecorder) -> None:
        real_write(recorder)
        path = recorder.directory / "events.jsonl"
        records = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(records[:-1]) + '\n{"partial"', encoding="utf-8")
        raise OSError("disk write interruption")

    monkeypatch.setattr(behavior.BehaviorRecorder, "_write_events", broken_write)
    with behavior.capture(tmp_path, "run", "fixture") as capture:
        assert capture is not None
        behavior.point("cognition", "observed", decision="control unaffected")
        behavior.annotation(run_status="PASS")

    summary = json.loads((capture.directory / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "incomplete"
    assert "disk write interruption" in summary["writer_error"]
    result = export_behavior(capture.directory)
    assert result["issues"] == {"unreadable_event": 1, "missing_end": 1, "missing_run_end": 1}
    assert _table(capture.directory, "cognition.csv")[0]["decision"] == "control unaffected"


@pytest.mark.asyncio
async def test_shadow_behavior_is_default_and_logs_timed_evidence_without_changes(
    tmp_path: Path,
) -> None:
    results = []
    for enabled in (False, True):
        runtime = DigitalPilotRuntime(
            ROOT, tmp_path, vision_timing="emma", random_seed=172, record_behavior=enabled,
        )
        _, workload, summary = await runtime.run()
        selected = {"production.execution", "guidance.command", "control.output"}
        telemetry = summary.with_name("telemetry.jsonl")
        events = [
            json.loads(line)
            for line in telemetry.read_text(encoding="utf-8").splitlines()
        ]
        payloads = [
            (event["event_type"], _semantic(event["payload"]))
            for event in events if event["event_type"] in selected
        ]
        results.append((workload.overall_workload, payloads))
        captures = list(summary.parent.glob("behavior/*"))
        if not enabled:
            assert captures == []
            continue
        (directory,) = captures
        events = _table(directory, "cognition.csv")
        timed = next(event for event in events if event["source"] == "shadow_timed_vision")
        assert float(timed["duration_model_ms"]) == pytest.approx(245.83, abs=0.01)
        consumed = next(event for event in events if event["request_id"] == timed["request_id"]
                        and event["name"] == "buffer.imaginal_change")
        assert timed["observed_sample_sequence"] == consumed["observed_sample_sequence"]
        assert int(timed["end_sequence"]) < int(consumed["start_sequence"])
        assert all(row["sent"] == "False" for row in _table(directory, "discrete_actions.csv"))
        assert all(row["sent"] == "False" for row in _table(directory, "continuous_controls.csv"))
    assert results[0] == results[1]
