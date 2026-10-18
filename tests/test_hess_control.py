from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from digital_pilot.control.factory import build_control_model
from digital_pilot.control.guidance import CognitiveTargetHold, GuidanceValidityError
from digital_pilot.control.hess import HessCalibrationError, HessControlModel
from digital_pilot.control.hess_config import HessParameters, HessPitchMapping
from digital_pilot.control.models import ControlModelLayer, ControlModelRegistry
from digital_pilot.types import (
    AircraftStateSnapshot,
    ControlOutput,
    FlightGuidanceCommand,
    GuidanceTarget,
)


def _snapshot(
    sequence: int,
    simulator_time_s: float,
    *,
    aircraft_id: str = "c172",
    identity_token: str = "c172-token",
    timestamp: datetime | None = None,
    stale_signals: frozenset[str] = frozenset(),
) -> AircraftStateSnapshot:
    return AircraftStateSnapshot(
        timestamp=timestamp or datetime.now(UTC),
        sequence=sequence,
        request_sequence=sequence,
        simulator_time_s=simulator_time_s,
        aircraft_id=aircraft_id,
        aircraft_identity_token=identity_token,
        signals={"attitude.pitch_deg": 0.0},
        source="fixture",
        stale_signals=stale_signals,
    )


def _command(
    command_id: str,
    *,
    pitch_deg: float,
    simulator_time_s: float,
    phase: str = "CLIMB",
    valid_for_s: float = 1.0,
    valid: bool = True,
) -> FlightGuidanceCommand:
    return FlightGuidanceCommand(
        command_id=command_id,
        target=GuidanceTarget(pitch_deg=pitch_deg),
        reason="test cognitive target",
        source_rule_id="test.rule",
        phase=phase,
        source="cognition",
        simulator_time_s=simulator_time_s,
        valid_for_s=valid_for_s,
        valid=valid,
        aircraft_id="c172",
        aircraft_identity_token="c172-token",
    )


def test_cognitive_target_is_held_when_cognition_has_no_new_output() -> None:
    hold = CognitiveTargetHold(max_snapshot_age_s=2.0)
    first = _command("intent-a", pitch_deg=5.0, simulator_time_s=10.0)

    assert hold.step(_snapshot(1, 10.0), first, current_phase="CLIMB") is first
    assert hold.step(_snapshot(2, 10.1), current_phase="CLIMB") is first
    assert hold.step(_snapshot(3, 10.2), current_phase="CLIMB") is first


def test_new_cognitive_target_replaces_the_held_target() -> None:
    hold = CognitiveTargetHold()
    first = _command("intent-a", pitch_deg=5.0, simulator_time_s=10.0)
    second = _command("intent-b", pitch_deg=2.0, simulator_time_s=10.1)

    hold.step(_snapshot(1, 10.0), first, current_phase="CLIMB")
    assert hold.step(_snapshot(2, 10.1), second, current_phase="CLIMB") is second
    assert hold.step(_snapshot(3, 10.2), current_phase="CLIMB") is second


def test_reset_discards_the_held_target() -> None:
    hold = CognitiveTargetHold()
    hold.step(
        _snapshot(1, 10.0),
        _command("intent", pitch_deg=5.0, simulator_time_s=10.0),
        current_phase="CLIMB",
    )

    hold.reset()

    with pytest.raises(GuidanceValidityError, match="No cognitive guidance"):
        hold.step(_snapshot(2, 10.1), current_phase="CLIMB")


@pytest.mark.parametrize(
    ("snapshot", "command", "phase", "message"),
    [
        (
            _snapshot(2, 10.1, stale_signals=frozenset({"attitude.pitch_deg"})),
            None,
            "CLIMB",
            "stale signals",
        ),
        (_snapshot(2, 11.1), None, "CLIMB", "expired"),
        (_snapshot(2, 10.1, aircraft_id="other"), None, "CLIMB", "identity"),
        (
            _snapshot(2, 10.1, identity_token="other-token"),
            None,
            "CLIMB",
            "identity",
        ),
        (_snapshot(2, 9.9), None, "CLIMB", "Simulator time regressed"),
        (_snapshot(2, 10.1), None, "CRUISE", "mission phase"),
        (
            _snapshot(2, 10.1),
            _command(
                "invalid", pitch_deg=5.0, simulator_time_s=10.1, valid=False
            ),
            "CLIMB",
            "invalid",
        ),
    ],
)
def test_cognitive_target_hold_fails_closed(
    snapshot: AircraftStateSnapshot,
    command: FlightGuidanceCommand | None,
    phase: str,
    message: str,
) -> None:
    snapshot = snapshot.model_copy(update={"timestamp": datetime.now(UTC)})
    hold = CognitiveTargetHold(max_snapshot_age_s=2.0)
    hold.step(
        _snapshot(1, 10.0),
        _command("intent", pitch_deg=5.0, simulator_time_s=10.0),
        current_phase="CLIMB",
    )

    with pytest.raises(GuidanceValidityError, match=message):
        hold.step(snapshot, command, current_phase=phase)


def test_cognitive_target_hold_rejects_stale_wall_timestamp_and_reordered_sequence() -> None:
    hold = CognitiveTargetHold(max_snapshot_age_s=0.5)
    hold.step(
        _snapshot(1, 10.0),
        _command("intent", pitch_deg=5.0, simulator_time_s=10.0),
        current_phase="CLIMB",
    )

    stale = _snapshot(
        2,
        10.1,
        timestamp=datetime.now(UTC) - timedelta(seconds=1.0),
    )
    with pytest.raises(GuidanceValidityError, match="snapshot is stale"):
        hold.step(stale, current_phase="CLIMB")

    with pytest.raises(GuidanceValidityError, match="sequence"):
        hold.step(_snapshot(1, 10.2), current_phase="CLIMB")


def test_guidance_target_rejects_non_finite_values() -> None:
    with pytest.raises(ValueError, match="finite"):
        GuidanceTarget(pitch_deg=float("nan"))


class _ConstantLegacyControl:
    control_model_id = "legacy_test"
    version = "1.0.0"
    supported_aircraft = ("*",)
    supported_tasks = ("*",)
    input_schema = "FlightGuidanceCommand+AircraftStateSnapshot/v1"
    output_schema = "ControlOutput/v1"
    parameter_schema = "test/v1"
    timing_model = "fixed_control_loop"
    limitations = ("test fixture",)
    validation_status = "shadow_only"

    def __init__(self) -> None:
        self.calls = 0

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        del command, snapshot, dt_s
        self.calls += 1
        return ControlOutput(
            control_model_id=self.control_model_id,
            pitch=0.9,
            roll=0.2,
            yaw=-0.1,
            throttle=0.7,
        )


def _hess_parameters(**updates: object) -> HessParameters:
    values: dict[str, object] = {
        "controller_version": "1.0.0",
        "profile_id": "reference_standard_pilot",
        "profile_version": "1.0.0",
        "skill_level": 0.5,
        "tau0_s": 0.0,
        "tau1_s": 0.0,
        "ke": 1.0,
        "kedot": 0.0,
        "sigma_mode": "hard_switch",
        "sigma_threshold": 10.0,
        "sigma_beta": 80.0,
        "k1": 0.12,
        "t1_s": 0.10,
        "k2_true": 0.20,
        "t2_true_s": 0.35,
        "alpha_m": 1.0,
        "delta_t2_s": 0.0,
        "internal_model_k": 2,
        "neuromuscular_frequency_rad_s": 10.0,
        "neuromuscular_damping": 0.707,
        "remnant_rms_n": 0.0,
        "remnant_bandwidth_hz": 1.5,
        "remnant_seed": 42,
        "error_rate_method": "low_pass_filtered_derivative",
        "error_rate_filter_cutoff_hz": 3.0,
        "yde_gain": 1.0,
        "max_pilot_output_n": 1.5,
    }
    values.update(updates)
    return HessParameters.model_validate(values)


def _mapping(*, calibrated: bool = True, pitch_sign: float = 1.0) -> HessPitchMapping:
    return HessPitchMapping(
        pitch_gain_ratio_per_n=0.1 if calibrated else None,
        pitch_sign=pitch_sign if calibrated else None,
        pitch_bias=0.0,
        pitch_deadzone_n=0.0,
        pitch_limit=0.3,
        pitch_rate_limit_per_s=None,
    )


def test_hess_owns_pitch_and_delegates_unsupported_axes() -> None:
    hess = HessControlModel(_hess_parameters(), _mapping(), _ConstantLegacyControl())
    command = _command("intent", pitch_deg=5.0, simulator_time_s=1.0)

    output = hess.compute(command, _snapshot(1, 1.0), dt_s=0.1)

    assert output.control_model_id == "hess"
    assert 0.0 < output.pitch <= 0.3
    assert output.roll == 0.2
    assert output.yaw == -0.1
    assert output.throttle == 0.7
    assert output.metadata["source_command_id"] == "intent"
    assert output.metadata["target_pitch_deg"] == 5.0
    assert output.metadata["actual_pitch_deg"] == 0.0
    assert output.metadata["tracking_error_deg"] == 5.0
    assert "hess_raw_pilot_output_n" in output.metadata
    assert "hess_limited_pilot_output_n" in output.metadata
    assert "hess_force_limit_hit" in output.metadata
    assert "hess_pitch_requested_before_limits" in output.metadata
    assert "hess_pitch_amplitude_limit_hit" in output.metadata
    assert "hess_pitch_rate_limit_hit" in output.metadata
    assert output.metadata["axis_ownership"] == {
        "pitch": "hess",
        "roll": "legacy_test",
        "yaw": "legacy_test",
        "throttle": "legacy_test",
    }


def test_new_target_updates_reference_without_resetting_hess_dynamics() -> None:
    hess = HessControlModel(_hess_parameters(), _mapping(), _ConstantLegacyControl())
    first = hess.compute(
        _command("intent-a", pitch_deg=0.5, simulator_time_s=1.0),
        _snapshot(1, 1.0),
        dt_s=0.1,
    )
    second = hess.compute(
        _command("intent-b", pitch_deg=0.5, simulator_time_s=1.1),
        _snapshot(2, 1.1),
        dt_s=0.1,
    )

    assert second.metadata["source_command_id"] == "intent-b"
    assert second.pitch != first.pitch
    assert second.metadata["hess_state"] != first.metadata["hess_state"]


def test_pitch_mapping_sign_is_explicit_and_reset_replays_exactly() -> None:
    positive = HessControlModel(_hess_parameters(), _mapping(), _ConstantLegacyControl())
    negative = HessControlModel(
        _hess_parameters(),
        _mapping(pitch_sign=-1.0),
        _ConstantLegacyControl(),
    )
    command = _command("intent", pitch_deg=5.0, simulator_time_s=1.0)
    snapshot = _snapshot(1, 1.0)

    first = positive.compute(command, snapshot, dt_s=0.1)
    inverted = negative.compute(command, snapshot, dt_s=0.1)
    positive.compute(
        _command("later", pitch_deg=5.0, simulator_time_s=1.1),
        _snapshot(2, 1.1),
        dt_s=0.1,
    )
    positive.reset()
    replay = positive.compute(
        _command("replay", pitch_deg=5.0, simulator_time_s=2.0),
        _snapshot(3, 2.0),
        dt_s=0.1,
    )

    assert inverted.pitch == pytest.approx(-first.pitch)
    assert replay.pitch == first.pitch
    assert replay.metadata["hess_state"] == first.metadata["hess_state"]


def test_uncalibrated_hess_fails_closed_and_control_layer_returns_null() -> None:
    hess = HessControlModel(
        _hess_parameters(), _mapping(calibrated=False), _ConstantLegacyControl()
    )
    command = _command("intent", pitch_deg=5.0, simulator_time_s=1.0)
    snapshot = _snapshot(1, 1.0)

    with pytest.raises(HessCalibrationError, match="calibration"):
        hess.compute(command, snapshot, dt_s=0.1)

    registry = ControlModelRegistry()
    registry.register(hess)
    output = ControlModelLayer(registry).compute(
        "hess", "1.0.0", command, snapshot, dt_s=0.1
    )
    assert output.control_model_id == "null"
    assert output.metadata["fallback_from"] == "hess"
    assert output.metadata["fault_type"] == "HessCalibrationError"


def test_hess_requires_explicit_timestep_and_pitch_target() -> None:
    hess = HessControlModel(_hess_parameters(), _mapping(), _ConstantLegacyControl())
    snapshot = _snapshot(1, 1.0)
    no_pitch = FlightGuidanceCommand(
        target=GuidanceTarget(altitude_ft=3000.0),
        reason="altitude only",
        source_rule_id="test.rule",
    )

    with pytest.raises(ValueError, match="timestep"):
        hess.compute(_command("intent", pitch_deg=5.0, simulator_time_s=1.0), snapshot)
    with pytest.raises(ValueError, match="pitch target"):
        hess.compute(no_pitch, snapshot, dt_s=0.1)


def test_control_factory_keeps_legacy_default_and_builds_shadow_compare() -> None:
    legacy = _ConstantLegacyControl()
    assert build_control_model(legacy=legacy) is legacy

    compare = build_control_model(
        selection="shadow_compare",
        legacy=legacy,
        hess_parameters=_hess_parameters(),
        hess_mapping=_mapping(),
    )
    output = compare.compute(
        _command("intent", pitch_deg=5.0, simulator_time_s=1.0),
        _snapshot(1, 1.0),
        dt_s=0.1,
    )
    assert output.control_model_id == "shadow_compare"
    assert output.metadata["simulator_write_authorized"] is False
    assert output.metadata["legacy_output"]["control_model_id"] == "legacy_test"
    assert output.metadata["hess_output"]["control_model_id"] == "hess"
    assert legacy.calls == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("pitch_gain_ratio_per_n", float("inf")),
        ("pitch_bias", float("nan")),
        ("pitch_deadzone_n", float("inf")),
        ("pitch_limit", float("inf")),
        ("pitch_rate_limit_per_s", float("inf")),
    ],
)
def test_hess_pitch_mapping_rejects_non_finite_values(field: str, value: float) -> None:
    values = _mapping().model_dump()
    values[field] = value

    with pytest.raises(ValueError, match="finite"):
        HessPitchMapping.model_validate(values)


@pytest.mark.parametrize(
    "missing_field",
    ["request_sequence", "simulator_time_s", "aircraft_identity_token"],
)
def test_held_target_rejects_loss_of_bound_snapshot_fields(missing_field: str) -> None:
    hold = CognitiveTargetHold()
    command = _command("intent", pitch_deg=5.0, simulator_time_s=1.0)
    hold.step(_snapshot(1, 1.0), command, current_phase="CLIMB")
    missing = _snapshot(2, 1.1).model_copy(update={missing_field: None})

    with pytest.raises(GuidanceValidityError, match="disappeared"):
        hold.step(missing, current_phase="CLIMB")


def test_hess_control_modules_have_no_simulator_or_network_imports() -> None:
    forbidden = {
        "socket",
        "digital_pilot.simulator",
        "digital_pilot.flight_control",
        "digital_pilot.ground_control",
    }
    for path in Path("src/digital_pilot/control").glob("hess*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        imported.update(
            node.module or ""
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        )
        assert not any(
            name == forbidden_name or name.startswith(f"{forbidden_name}.")
            for name in imported
            for forbidden_name in forbidden
        )
