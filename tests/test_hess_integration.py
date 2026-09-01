from __future__ import annotations

import json
from pathlib import Path

import pytest

from digital_pilot.control.hess import HessCalibrationError
from digital_pilot.runtime import DigitalPilotRuntime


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
