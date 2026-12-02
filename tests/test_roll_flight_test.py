import csv
from types import SimpleNamespace

import pytest
from test_roll_mission import airborne

from digital_pilot import behavior
from digital_pilot.navigation_flight import NavigationScenario, NavigationScenarioConfig
from digital_pilot.roll_flight_test import (
    RollFlightExperiment,
    RollFlightTestConfig,
    excitation,
    verify_airborne,
)
from digital_pilot.types import ControlOutput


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


@pytest.mark.parametrize("mode", ["identify", "navigation"])
@pytest.mark.asyncio
async def test_experiment_behavior_records_samples_and_navigation_decisions(
    tmp_path, monkeypatch, mode,
) -> None:
    navigation = NavigationScenarioConfig(kind="path_follow") if mode == "navigation" else None
    cfg = RollFlightTestConfig(
        run_id="test", mode=mode, navigation=navigation, settle_s=10, test_s=8,
    )
    experiment = RollFlightExperiment.__new__(RollFlightExperiment)
    experiment.config = cfg
    experiment.directory = tmp_path
    experiment.events_path = tmp_path / "events.jsonl"
    experiment.control_path = tmp_path / "samples.jsonl"
    experiment.roll_channel = None
    experiment.calibration = None
    experiment.package = SimpleNamespace(content_hash="test")
    experiment.previous_command = None
    experiment.writes = 0
    experiment.navigation = NavigationScenario(navigation) if navigation else None
    experiment.authority = SimpleNamespace(state=SimpleNamespace(value="OBSERVE_ONLY"))
    snapshots = 0

    async def read_snapshot():
        nonlocal snapshots
        snapshots += 1
        snapshot = airborne(snapshots)
        snapshot.signals.update({
            "altitude.msl_ft": float(cfg.altitude_ft),
            "simulator.paused": False,
            "simulator.planepath_override": 0.0,
            "simulator.time_s": snapshots * 0.1,
            "navigation.heading_true_deg": 80.0,
            "navigation.track_true_deg": 80.0,
        })
        return snapshot

    async def write(output):
        experiment.writes += 1
        behavior.point("detail", "readback", readback_roll=output.roll)
        return output.roll

    async def no_sleep(_):
        return None

    def compute(*args, **kwargs):
        return ControlOutput(
            control_model_id="fixture", pitch=0, roll=0, yaw=0, throttle=0.5,
            metadata={"hess_roll": {"reference_deg": 0}},
        )

    experiment.adapter = SimpleNamespace(read_snapshot=read_snapshot, observation_datarefs={})
    experiment.controller = SimpleNamespace(
        hess=SimpleNamespace(configuration_hash="fixture"), compute=compute,
    )
    monkeypatch.setattr(experiment, "setup", read_snapshot)
    monkeypatch.setattr(experiment, "write", write)
    monkeypatch.setattr("digital_pilot.roll_flight_test.asyncio.sleep", no_sleep)
    monkeypatch.setattr("digital_pilot.roll_flight_test.sha256_file", lambda _: "fixture")
    report = await experiment.run()
    assert report["status"] == "COMPLETED_MEASUREMENTS"
    (directory,) = list(tmp_path.glob("behavior/*"))
    with (directory / "continuous_controls.csv").open(encoding="utf-8-sig") as stream:
        controls = list(csv.DictReader(stream))
    assert len(controls) == report["control_writes"]
    assert all(row["roll"] == row["readback_roll"] for row in controls)
    with (directory / "cognition.csv").open(encoding="utf-8-sig") as stream:
        decisions = {row["span_id"]: row for row in csv.DictReader(stream)}
    observed = [decisions[row["decision_id"]]["name"] for row in controls]
    assert ("navigation.decision" in observed) is (mode == "navigation")
