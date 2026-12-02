from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from digital_pilot.full_mission import MissionPhaseState
from digital_pilot.perception.mission_vision import (
    DISPLAY_DATAREFS,
    HEADING,
    IAS,
    OIL,
    MissionVisionFrame,
    MissionVisionMonitor,
    example_frames,
)
from digital_pilot.perception.mission_vision_analysis import analyze_mission_vision
from digital_pilot.perception.timed_vision import VisionTimingConfig

CONFIG = Path("configs/aircraft/xplane11.laminar.c172sp.steam/vision_timing.yaml")


def _frame(
    sequence: int,
    time_s: float,
    phase: str = "CLIMB",
    *,
    ias: float | None = 85.0,
    paused: bool = False,
) -> MissionVisionFrame:
    return MissionVisionFrame(
        sequence=sequence,
        simulator_time_s=time_s,
        received_at=datetime.fromtimestamp(time_s, UTC),
        phase=MissionPhaseState(phase),
        target_ias_kt=70.0,
        paused=paused,
        ias_kt=ias,
        pitch_deg=4.0,
        heading_deg=84.0,
        oil_psi=55.0,
    )


def test_phase_change_cancels_pending_request_and_keeps_committed_eye_movement() -> None:
    monitor = MissionVisionMonitor(VisionTimingConfig.load(CONFIG), "emma", recheck=True)
    (first,) = monitor.feed(_frame(0, 0.0, "BEFORE_TAKEOFF"))
    assert first["object_id"] == OIL
    assert monitor.feed(_frame(1, 0.15, "BEFORE_TAKEOFF")) == []
    changed = monitor.feed(_frame(2, 0.2, "ROLLOUT"))
    assert [event["event"] for event in changed] == ["observation", "request"]
    assert changed[0]["failure"] == "cancelled"
    assert changed[0]["phase"] == "BEFORE_TAKEOFF"
    assert changed[1]["object_id"] == HEADING
    monitor.feed(_frame(3, 0.24, "ROLLOUT"))
    assert monitor.vision.fixation == OIL


@pytest.mark.parametrize("mode", ["fixed", "emma"])
def test_recheck_waits_for_new_sample_and_does_not_use_future_frame(mode: str) -> None:
    monitor = MissionVisionMonitor(VisionTimingConfig.load(CONFIG), mode, recheck=True)
    events = []
    for sequence, ias in enumerate([85.0, 65.0, 66.0, 67.0, 68.0]):
        events.extend(monitor.feed(_frame(sequence, sequence / 10.0, ias=ias)))
    observations = [event for event in events if event["event"] == "observation"]
    first, second = observations
    assert first["sample_sequence"] == 0 and first["value"] == 85.0
    assert first["at_ms"] <= first["received_at_ms"]
    assert second["object_id"] == IAS and second["sample_sequence"] > first["sample_sequence"]
    decisions = [event for event in events if event["event"] == "decision"]
    assert [event["status"] for event in decisions] == ["detected", "cleared"]
    assert decisions[-1]["parent_request_id"] == first["request_id"]
    assert second["sample_at_ms"] <= second["at_ms"] <= decisions[-1]["at_ms"]


def test_pause_and_gap_do_not_advance_pending_visual_work() -> None:
    monitor = MissionVisionMonitor(VisionTimingConfig.load(CONFIG), "fixed", recheck=True)
    monitor.feed(_frame(0, 0.0))
    assert monitor.feed(_frame(1, 0.05)) == []
    assert monitor.feed(_frame(2, 0.1, paused=True)) == []
    assert monitor.feed(_frame(3, 0.5, paused=True)) == []
    assert monitor.feed(_frame(4, 0.6)) == []
    result = monitor.feed(_frame(5, 0.7))
    assert next(event for event in result if event["event"] == "observation")["at_ms"] == 85.0

    monitor = MissionVisionMonitor(VisionTimingConfig.load(CONFIG), "fixed", recheck=True)
    monitor.feed(_frame(0, 0.0))
    resumed = monitor.feed(_frame(1, 1.2))
    assert [event["event"] for event in resumed] == ["observation", "request"]
    assert resumed[0]["failure"] == "cancelled"
    assert resumed[1]["at_ms"] == 1200.0


def test_raw_negative_ias_is_preserved_with_the_gauge_at_its_zero_stop() -> None:
    frame = _frame(0, 0.0, "BEFORE_TAKEOFF", ias=-21.0)
    assert frame.ias_kt == -21.0
    assert next(item.value for item in frame.scene().objects if item.object_id == IAS) == 0.0


def test_replay_exports_preliminary_comparison_and_cognition_counts(tmp_path: Path) -> None:
    samples = tmp_path / "frames.jsonl"
    samples.write_text(
        "".join(frame.model_dump_json() + "\n" for frame in example_frames()), encoding="utf-8"
    )
    summary = analyze_mission_vision(samples, CONFIG, tmp_path, capture={"source": "synthetic"})
    assert summary["status"] == "preliminary"
    assert summary["issues"] == ["engineering_fixture"]
    combined = summary["latency"][0]
    assert combined["faster"] > 0 and combined["slower"] > 0
    assert combined["fixed"]["latency_ms"]["median"] == 85.0
    assert combined["delta_emma_minus_fixed_ms"]["n"] == combined["emma"]["latency_ms"]["n"]
    assert any(row["missed"] for row in summary["cognition"])
    for name in ("visual_observations.csv", "airspeed_episodes.csv", "vision_summary.json"):
        assert (tmp_path / name).stat().st_size > 100


def test_xplane_capture_requires_complete_return_route(tmp_path: Path) -> None:
    capture = {
        "source": "xplane",
        "stage": "G14",
        "frames": 840,
        "dropped_frames": 0,
        "vision_configuration_sha256": hashlib.sha256(CONFIG.read_bytes()).hexdigest(),
        "display_datarefs": DISPLAY_DATAREFS,
        "result": {"status": "PASS", "final_phase": "COMPLETE", "authority_released": True},
    }
    samples = tmp_path / "frames.jsonl"
    frames = example_frames()
    samples.write_text(
        "".join(frame.model_dump_json() + "\n" for frame in frames), encoding="utf-8"
    )
    incomplete = analyze_mission_vision(samples, CONFIG, tmp_path, capture=capture)
    assert incomplete["issues"] == ["missing_return_legs"]

    legs = ("outbound", "crosswind", "downwind", "base", "final")
    enriched = [
        frame.model_copy(update={"waypoint_id": f"return.{legs[frame.sequence % 60 // 12]}"})
        if frame.phase == "RETURN"
        else frame
        for frame in frames
    ]
    samples.write_text(
        "".join(frame.model_dump_json() + "\n" for frame in enriched), encoding="utf-8"
    )
    complete = analyze_mission_vision(samples, CONFIG, tmp_path, capture=capture)
    assert complete["status"] == "validated_capture"
    assert complete["issues"] == []
