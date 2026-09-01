from __future__ import annotations

import json
from pathlib import Path

import pytest

from digital_pilot.registry.repositories import DatasetRepository
from digital_pilot.runtime import DigitalPilotRuntime
from digital_pilot.telemetry import TelemetryReplay


@pytest.mark.asyncio
async def test_phase1_fixture_run_is_traceable_and_never_writes(tmp_path: Path) -> None:
    manifest, workload, summary_path = await DigitalPilotRuntime(
        Path.cwd(), tmp_path, "fixture"
    ).run()
    assert manifest.state_source == "fixture"
    assert workload.workload_timeline
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["simulator_writes"] == 0
    telemetry_path = summary_path.parent / "telemetry.jsonl"
    events = [json.loads(line) for line in telemetry_path.read_text(encoding="utf-8").splitlines()]
    event_types = {event["event_type"] for event in events}
    assert "production.matching" in event_types
    assert "cockpit_action.shadow" in event_types
    assert "assessment.workload" in event_types
    assert "assessment.situation_awareness" in event_types
    assert "assessment.skill_diagnostic" in event_types
    assert all(event.get("payload", {}).get("xpc_write") is not True for event in events)
    replay = TelemetryReplay(telemetry_path)
    replay.verify_run(manifest.run_id)
    assert len(replay.events()) == len(events)


@pytest.mark.asyncio
async def test_profile_and_seed_overrides_are_manifested_and_behavioral(tmp_path: Path) -> None:
    standard_manifest, _, standard_summary = await DigitalPilotRuntime(
        Path.cwd(),
        tmp_path / "standard",
        "fixture",
        random_seed=11,
    ).run()
    slow_manifest, slow_workload, slow_summary = await DigitalPilotRuntime(
        Path.cwd(),
        tmp_path / "slow",
        "fixture",
        pilot_profile_id="slow_visual_scan_pilot",
        random_seed=12,
    ).run()
    assert standard_manifest.random_seed == 11
    assert slow_manifest.random_seed == 12
    assert standard_manifest.configuration_hash != slow_manifest.configuration_hash

    def events(path: Path) -> list[dict[str, object]]:
        return [
            json.loads(line)
            for line in (path.parent / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()
        ]

    standard_events = events(standard_summary)
    slow_events = events(slow_summary)
    standard_visual = next(
        event for event in standard_events if event["event_type"] == "perception.attend"
    )
    slow_visual = next(event for event in slow_events if event["event_type"] == "perception.attend")
    slow_payload = slow_visual["payload"]
    standard_payload = standard_visual["payload"]
    assert isinstance(slow_payload, dict) and isinstance(standard_payload, dict)
    assert slow_payload["duration_ms"] > standard_payload["duration_ms"]
    assert slow_workload.overall_workload > 0.0


def test_paper_parameters_are_isolated_from_aircraft_safety_defaults() -> None:
    paper = Path("configs/paper_replication/xu_2024.yaml").read_text(encoding="utf-8")
    safety = Path("configs/aircraft/xplane11.laminar.c172sp.steam/safety_envelope.yaml").read_text(
        encoding="utf-8"
    )
    assert "rotation_threshold_kt: 55" in paper
    assert "rotation_threshold_kt" not in safety
    assert "write_authority: prohibited" in safety


def test_paper_validation_data_loads_through_dataset_repository() -> None:
    dataset = DatasetRepository().load(Path("configs/datasets/xu_2024_reference/1.0.0.yaml"))
    assert dataset.dataset_id == "xu_2024_reference"
    assert len(dataset.records) >= 5
