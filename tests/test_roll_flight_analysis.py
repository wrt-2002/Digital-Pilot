import json

import pytest

from digital_pilot.roll_flight_analysis import analyze_experiment
from digital_pilot.roll_flight_test import RollFlightTestConfig


def evidence(tmp_path):
    cfg = RollFlightTestConfig(run_id="fixture", mode="baseline")
    (tmp_path / "report.json").write_text(
        json.dumps(
            {
                "run_id": cfg.run_id,
                "config": cfg.model_dump(),
                "status": "COMPLETED_MEASUREMENTS",
                "authority_state": "RELEASED",
                "cleanup_errors": [],
            }
        )
    )
    (tmp_path / "configuration.json").write_text("{}")
    rows = []
    for i in range(640):
        t = i * 0.1
        bank = cfg.bank_targets_deg[min(int(t / 8), 7)]
        rows.append(
            {
                "testing": True,
                "test_time_s": t,
                "sample_dt_s": 0.1,
                "roll_readback": 0,
                "snapshot": {
                    "signals": {
                        "simulator.planepath_override": 0,
                        "simulator.paused": False,
                        "airframe.on_ground": False,
                        "airspeed.true_kt": 90,
                        "airspeed.indicated_kt": 84,
                        "attitude.roll_deg": bank,
                        "rates.roll_deg_s": 0,
                        "aero.sideslip_deg": 0,
                        "altitude.msl_ft": 4000,
                    }
                },
                "output": {"roll": 0, "metadata": {"tracking_error_deg": 0.1}},
            }
        )
    return rows


def test_analysis_uses_actual_samples_and_rejects_missing_steps(tmp_path) -> None:
    rows = evidence(tmp_path)
    path = tmp_path / "samples.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows))
    report = analyze_experiment(tmp_path)
    assert report["accepted"]
    assert report["state_metrics"]["pitch_tracking_rmse_deg"] == pytest.approx(0.1)
    path.write_text("\n".join(json.dumps(r) for r in rows[:300]))
    assert not analyze_experiment(tmp_path)["accepted"]


def test_frozen_state_is_not_flight_evidence(tmp_path) -> None:
    rows = evidence(tmp_path)
    rows[100]["snapshot"]["signals"]["simulator.planepath_override"] = 1
    (tmp_path / "samples.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    with pytest.raises(ValueError, match="Frozen"):
        analyze_experiment(tmp_path)


def test_validation_cannot_pass_without_active_hess_channel(tmp_path) -> None:
    rows = evidence(tmp_path)
    report_path = tmp_path / "report.json"
    report = json.loads(report_path.read_text())
    report["config"]["mode"] = "validate"
    report_path.write_text(json.dumps(report))
    (tmp_path / "samples.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    result = analyze_experiment(tmp_path)
    assert not result["accepted"]
    assert not result["checks"]["hess_roll_active"]


def test_final_five_seconds_cannot_hide_error_in_last_two(tmp_path) -> None:
    rows = evidence(tmp_path)
    for row in rows:
        if 3 <= row["test_time_s"] < 6:
            row["snapshot"]["signals"]["attitude.roll_deg"] = 1.5
    (tmp_path / "samples.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    result = analyze_experiment(tmp_path)
    assert not result["steps"][0]["passed"]
    assert result["steps"][0]["tail_bank_mae_deg"] > 0.5


@pytest.mark.parametrize("duration,passed", [(0.5000000000000001, True), (0.52, False)])
def test_force_limit_duration_only_tolerates_roundoff(tmp_path, duration, passed) -> None:
    rows = evidence(tmp_path)
    for row in rows:
        bank = row["snapshot"]["signals"]["attitude.roll_deg"]
        row["output"]["metadata"]["hess_roll"] = {
            "reference_deg": bank,
            "actual_deg": bank,
            "maximum_continuous_force_limit_s": duration,
        }
    (tmp_path / "samples.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    assert analyze_experiment(tmp_path)["checks"]["maximum_continuous_force_limit_s"] is passed
