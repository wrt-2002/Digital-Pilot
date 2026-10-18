import math

import pytest
from test_full_mission import _config
from test_roll_mission import airborne, channel, guidance

from digital_pilot.mission_execution import FullMissionExecutor
from digital_pilot.roll_metrics import analyze_roll_records


def record(error: float, dt: float, mode: str = "direct", hit: bool = False):
    return {"event_type": "control_write", "phase": "CRUISE", "control": {
        "metadata": {"hess_roll": {"active": True, "composition": mode,
                                    "sample_dt_s": dt, "error_deg": error,
                                    "force_limit_hit": hit}}}}


def test_weighted_metrics_and_shadow_separation() -> None:
    report = analyze_roll_records([record(1, 0.1), record(3, 0.3, hit=True),
                                   record(100, 0.1, "shadow")])
    direct = report["by_composition"]["direct"]
    assert direct["bank_error_rmse_deg"] == pytest.approx(math.sqrt(7))
    assert direct["force_limit_time_fraction"] == pytest.approx(0.75)
    assert direct["cross_track_rmse_m"] is None
    assert report["by_composition"]["shadow"]["bank_error_rmse_deg"] == 100
    assert analyze_roll_records([])["status"] == "NOT_EVALUATED"
    assert analyze_roll_records([record(float("nan"), .1)])["invalid_samples"] == 1


@pytest.mark.parametrize("mode", ["shadow", "direct"])
def test_actual_control_metric_uses_applied_reference(mode: str) -> None:
    from test_full_mission import _hess_mission_controller

    model = _hess_mission_controller()
    model.roll_channel = channel(mode)
    snapshot = airborne(1)
    output = model.compute(guidance(), snapshot, .1)
    executor = object.__new__(FullMissionExecutor)
    executor.config = _config()
    sample = executor._control_sample(guidance(), snapshot, output)
    expected = 0 if mode == "shadow" else output.metadata["hess_roll"]["reference_deg"]
    assert sample.target_roll_deg == expected
    assert sample.roll_error_deg == expected - snapshot.signals["attitude.roll_deg"]
