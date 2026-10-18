import pytest
from test_roll_mission import airborne

from digital_pilot.roll_flight_test import (
    RollFlightExperiment,
    RollFlightTestConfig,
    excitation,
    verify_airborne,
)


def test_doublet_has_no_net_command_and_both_directions() -> None:
    cfg = RollFlightTestConfig(run_id="test", mode="identify")
    commands = [excitation(i + 0.01, cfg) for i in range(8)]
    assert sum(commands) == 0
    assert max(commands) == 0.04
    assert min(commands) == -0.04


@pytest.mark.parametrize(
    "signal,value",
    [
        ("attitude.roll_deg", 23),
        ("attitude.pitch_deg", 16),
        ("aero.sideslip_deg", 11),
        ("rates.roll_deg_s", 31),
        ("airframe.on_ground", True),
        ("altitude.agl_ft", 900),
        ("simulator.planepath_override", 1),
        ("simulator.paused", True),
        ("airspeed.indicated_kt", 60),
        ("automation.autopilot_engaged", True),
    ],
)
def test_live_envelope_rejects_out_of_range(signal, value) -> None:
    cfg = RollFlightTestConfig(run_id="test", mode="identify")
    snapshot = airborne(1)
    snapshot.signals.update(
        {"altitude.msl_ft": 4000, "simulator.paused": False, "simulator.planepath_override": 0}
    )
    verify_airborne(snapshot, cfg)
    snapshot.signals[signal] = value
    with pytest.raises(RuntimeError):
        verify_airborne(snapshot, cfg)


def test_experiment_rejects_large_targets_and_path_escape_run_id() -> None:
    with pytest.raises(ValueError):
        RollFlightTestConfig(run_id="test", mode="validate", bank_targets_deg=(25,))
    with pytest.raises(ValueError):
        RollFlightTestConfig(run_id="../other", mode="identify")


@pytest.mark.parametrize("mode", ["identify", "baseline"])
def test_baseline_cannot_bypass_independent_calibration(tmp_path, mode) -> None:
    from test_hess_roll import manifest

    cfg = RollFlightTestConfig(run_id="test", mode=mode)
    with pytest.raises(ValueError, match="original roll path"):
        RollFlightExperiment(tmp_path, cfg, "test authorization", manifest(composition="direct"))
    assert not (tmp_path / "test-results").exists()
