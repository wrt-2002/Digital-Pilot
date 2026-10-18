from pathlib import Path

import pytest

from digital_pilot.control.hess_roll import HessRollControlModel, RollOutputComposer
from digital_pilot.control.roll_config import HessRollManifest, RollExecutionConfig
from digital_pilot.types import AircraftStateSnapshot


def manifest(**execution: object) -> HessRollManifest:
    model = HessRollManifest.load(Path("configs/control_models/hess_roll/manifest.yaml"))
    values = model.model_dump(mode="python")
    values["mapping"] = {"gain_ratio_per_n": 0.1, "sign": 1}
    values["execution"].update(execution)
    return HessRollManifest.model_validate(values)


def state(sequence: int, roll: float = 0) -> AircraftStateSnapshot:
    return AircraftStateSnapshot(aircraft_id="test", source="fixture", sequence=sequence,
                                 simulator_time_s=sequence * 0.1, signals={
                                     "attitude.roll_deg": roll,
                                     "rates.roll_deg_s": 0, "aero.sideslip_deg": 0,
                                 })


def test_independent_state_and_substeps_are_reproducible() -> None:
    left, right, replay = [HessRollControlModel(manifest()) for _ in range(3)]
    outputs = []
    for i in range(1, 21):
        value, trace = left.step(5, state(i), 0.1)
        outputs.append(value)
        right.step(-5, state(i), 0.1)
        assert trace["core_steps"] == 5
    assert outputs == [replay.step(5, state(i), 0.1)[0] for i in range(1, 21)]
    assert right.last_result is not None and left.last_result is not None
    assert right.last_result.tracking_error_deg == -left.last_result.tracking_error_deg


def test_time_identity_and_missing_rate_rejected() -> None:
    model = HessRollControlModel(manifest())
    model.step(5, state(1), 0.1)
    with pytest.raises(ValueError, match="continuity"):
        model.step(5, state(1), 0.1)
    with pytest.raises(ValueError, match="sample gap"):
        model.step(5, state(2), 0.5)
    missing = state(3)
    del missing.signals["rates.roll_deg_s"]
    with pytest.raises(ValueError, match="rates.roll"):
        model.step(5, missing, 0.1)


def test_composer_limits_reversals_and_audits_real_derivative() -> None:
    composer = RollOutputComposer(RollExecutionConfig(composition="direct"))
    previous, rate = 0.0, 0.0
    for target in [2.0] * 30 + [-2.0] * 30:
        command, trace = composer.step(target, 0, 0.1)
        actual_rate = (command - previous) / 0.1
        assert abs(command) <= 0.4
        assert abs(actual_rate) <= 0.4 + 1e-12
        assert trace["command_acceleration_per_s2"] == pytest.approx((actual_rate-rate)/0.1)
        if not trace["hard_boundary_override"]:
            assert abs(actual_rate-rate) <= 0.1 + 1e-12
        previous, rate = command, actual_rate


def test_shadow_never_changes_legacy_output() -> None:
    composer = RollOutputComposer(RollExecutionConfig())
    assert composer.step(100, -0.123, 0.1)[0] == -0.123


def test_simulator_time_jump_cannot_hide_behind_small_caller_dt() -> None:
    model = HessRollControlModel(manifest())
    model.step(5, state(1), .1)
    with pytest.raises(ValueError, match="continuity"):
        model.step(5, state(2).model_copy(update={"simulator_time_s": 10}), .1)
    assert model.previous is None
