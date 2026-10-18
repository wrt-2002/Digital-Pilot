from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from digital_pilot.control.hess import HessCalibrationError
from digital_pilot.runtime import DigitalPilotRuntime
from digital_pilot.types import AircraftStateSnapshot


def _events(summary_path: Path) -> list[dict[str, object]]:
    telemetry_path = summary_path.with_name("telemetry.jsonl")
    return [
        json.loads(line)
        for line in telemetry_path.read_text(encoding="utf-8").splitlines()
    ]


@pytest.mark.asyncio
async def test_hess_shadow_fixture_records_full_chain_and_zero_writes(tmp_path: Path) -> None:
    manifest, _, summary_path = await DigitalPilotRuntime(
        Path.cwd(),
        tmp_path,
        "fixture",
        control_model_id="hess",
        hess_pitch_gain_ratio_per_n=0.1,
        hess_pitch_sign=1.0,
    ).run()

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    events = _events(summary_path)
    event_types = {str(event["event_type"]) for event in events}
    assert summary["simulator_writes"] == 0
    assert manifest.control_model_id == "hess"
    assert manifest.control_model_version == "1.3.0"
    assert manifest.control_model_config_hash
    assert {
        "guidance.command",
        "control.hess",
        "control.output",
        "safety.decision",
    } <= event_types
    hess_event = next(event for event in events if event["event_type"] == "control.hess")
    payload = hess_event["payload"]
    assert isinstance(payload, dict)
    assert payload["source_command_id"]
    assert payload["target_pitch_deg"] == 7.0
    assert payload["actual_pitch_deg"] == 0.0
    assert payload["tracking_error_deg"] == 7.0
    assert payload["hess_state"]["neuromuscular_output"] == pytest.approx(0.0)
    assert payload["controller_config_hash"] == manifest.control_model_config_hash
    safety = next(event for event in events if event["event_type"] == "safety.decision")
    safety_payload = safety["payload"]
    assert isinstance(safety_payload, dict)
    assert safety_payload["allowed"] is True
    assert safety_payload["simulator_write_attempted"] is False


@pytest.mark.asyncio
async def test_shadow_compare_records_both_outputs_and_never_writes(tmp_path: Path) -> None:
    manifest, _, summary_path = await DigitalPilotRuntime(
        Path.cwd(),
        tmp_path,
        "fixture",
        control_model_id="shadow_compare",
        hess_pitch_gain_ratio_per_n=0.1,
        hess_pitch_sign=1.0,
    ).run()

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    events = _events(summary_path)
    comparison = next(
        event for event in events if event["event_type"] == "control.shadow_compare"
    )
    payload = comparison["payload"]
    assert isinstance(payload, dict)
    assert manifest.control_model_id == "shadow_compare"
    assert summary["simulator_writes"] == 0
    assert payload["simulator_write_authorized"] is False
    assert payload["legacy_output"]["control_model_id"] == "cascaded_pid"
    assert payload["hess_output"]["control_model_id"] == "hess"


@pytest.mark.asyncio
async def test_hess_runtime_without_mapping_fails_closed(tmp_path: Path) -> None:
    runtime = DigitalPilotRuntime(
        Path.cwd(), tmp_path, "fixture", control_model_id="hess"
    )

    with pytest.raises(HessCalibrationError, match="calibration"):
        await runtime.run()


@pytest.mark.asyncio
async def test_legacy_alias_records_canonical_controller_identity(tmp_path: Path) -> None:
    manifest, _, _ = await DigitalPilotRuntime(
        Path.cwd(), tmp_path, "fixture", control_model_id="legacy"
    ).run()

    assert manifest.control_model_id == "cascaded_pid"
    assert manifest.control_model_version == "1.0.0"


@pytest.mark.asyncio
async def test_runtime_rejects_unresolved_controller_version(tmp_path: Path) -> None:
    runtime = DigitalPilotRuntime(
        Path.cwd(),
        tmp_path,
        "fixture",
        control_model_id="hess",
        control_model_version="99.0.0",
        hess_pitch_gain_ratio_per_n=0.1,
        hess_pitch_sign=1.0,
    )

    with pytest.raises(ValueError, match="version"):
        await runtime.run()


@pytest.mark.asyncio
async def test_xpc_shadow_processes_snapshots_online_with_one_held_intent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = DigitalPilotRuntime(
        Path.cwd(),
        tmp_path,
        "xpc",
        duration_s=0.3,
        sample_hz=10.0,
        control_model_id="hess",
        hess_pitch_gain_ratio_per_n=0.1,
        hess_pitch_sign=1.0,
    )
    sequence = 0

    async def fresh_snapshot(_: object) -> AircraftStateSnapshot:
        nonlocal sequence
        sequence += 1
        return AircraftStateSnapshot(
            timestamp=datetime.now(UTC),
            sequence=sequence,
            request_sequence=sequence,
            simulator_time_s=1.0 + sequence * 0.1,
            aircraft_id="xplane11.laminar.c172sp.steam",
            aircraft_identity_token="c172-test",
            signals={
                "attitude.pitch_deg": 0.0,
                "attitude.roll_deg": 0.0,
                "navigation.heading_deg": 74.0,
                "airspeed.indicated_kt": 0.0,
                "altitude.msl_ft": 1055.0,
                "vertical_speed.fpm": 0.0,
                "electrical.master": False,
                "avionics.master": False,
                "ignition.key_position": 0.0,
                "engine.throttle_ratio": 0.0,
                "engine.mixture_ratio": 0.0,
                "wing.flap_ratio": 0.0,
                "fuel.total_lb": 180.0,
                "simulator.time_s": 1.0 + sequence * 0.1,
                "lighting.beacon": False,
                "engine.fuel_pump": False,
                "engine.oil_pressure_psi": 55.0,
                "automation.autopilot_engaged": False,
                "pilot_input.pitch": 0.0,
                "pilot_input.roll": 0.0,
                "pilot_input.yaw": 0.0,
            },
            source="xpc",
        )

    monkeypatch.setattr(runtime, "_snapshot", fresh_snapshot)
    _, _, summary_path = await runtime.run()
    events = _events(summary_path)
    controls = [event for event in events if event["event_type"] == "control.hess"]
    guidance = [event for event in events if event["event_type"] == "guidance.command"]

    assert len(controls) == 3
    assert len(guidance) == 1
    assert len({event["payload"]["source_command_id"] for event in controls}) == 1
