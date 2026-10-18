from __future__ import annotations

import json
from pathlib import Path

import pytest

from digital_pilot.full_mission import FullMissionConfig
from digital_pilot.mission_metrics import (
    FULL_FLOW_PHASES,
    analyze_mission_audit,
    write_mission_metrics,
)

CONFIG_PATH = Path("configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml")


def _control_record(phase: str, sequence: int) -> dict[str, object]:
    airborne = phase not in {
        "TAKEOFF_ROLL",
        "TOUCHDOWN",
        "ROLLOUT",
        "STOP",
        "AFTER_LANDING",
        "SHUTDOWN",
        "COMPLETE",
    }
    vertical_speed = -500.0 if phase == "APPROACH" else 0.0
    airspeed = 65.0 if airborne else 30.0
    return {
        "run_id": "metrics-test",
        "stage": "G14",
        "event_type": "control_write",
        "phase": phase,
        "simulator_time_s": float(sequence),
        "target_values": [0.1, 0.0, 0.0, 0.5],
        "actual_values": [0.1, 0.0, 0.0, 0.5],
        "control": {
            "control_model_id": "hess",
            "pitch": 0.1,
            "roll": 0.0,
            "yaw": 0.0,
            "throttle": 0.5,
            "metadata": {
                "tracking_error_deg": 1.0,
                "hess_raw_pilot_output_n": 0.5,
                "hess_limited_pilot_output_n": 0.5,
                "hess_force_limit_hit": False,
                "hess_state": {
                    "unconstrained_pilot_output_n": 0.5,
                    "total_pilot_output_n": 0.5,
                    "pilot_output_limit_hit": False,
                },
                "calibration_id": "test-calibration",
                "pitch_composition": "hess_direct",
                "hess_applied_authority_fraction": 0.15,
                "hess_pitch_amplitude_limit_hit": False,
                "hess_pitch_rate_limit_hit": False,
                "final_pitch_amplitude_limit_hit": False,
                "final_pitch_rate_limit_hit": False,
                "final_pitch_acceleration_limit_hit": False,
                "hess_maximum_continuous_force_limit_s": 0.0,
            },
        },
        "control_sample": {
            "source_rule_id": f"mission.cykf08.{phase.lower()}",
            "waypoint_id": None,
            "target_heading_deg": 74.0,
            "target_airspeed_kt": airspeed,
            "target_altitude_ft": 4000.0,
            "target_pitch_deg": 2.0,
            "target_roll_deg": 0.0,
            "actual_heading_deg": 74.0,
            "actual_airspeed_kt": airspeed,
            "actual_altitude_ft": 4000.0,
            "actual_agl_ft": 1000.0 if airborne else 0.0,
            "actual_pitch_deg": 1.0,
            "actual_roll_deg": 0.0,
            "vertical_speed_fpm": vertical_speed,
            "ground_speed_mps": 0.0,
            "runway_along_m": 500.0,
            "runway_cross_track_m": 0.0,
            "on_ground": not airborne,
            "heading_error_deg": 0.0,
            "airspeed_error_kt": 0.0,
            "altitude_error_ft": 0.0,
            "pitch_error_deg": 1.0,
            "roll_error_deg": 0.0,
        },
    }


def _write_records(path: Path, records: list[dict[str, object]]) -> None:
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
    )


def test_full_flow_metrics_report_and_csv_are_generated(tmp_path: Path) -> None:
    audit = tmp_path / "mission_audit.jsonl"
    _write_records(
        audit,
        [_control_record(phase, index) for index, phase in enumerate(FULL_FLOW_PHASES)],
    )

    report = write_mission_metrics(
        audit,
        FullMissionConfig.load(CONFIG_PATH),
        tmp_path / "reports",
        mission_status="PASS",
    )

    assert report["verdict"] == "PASS"
    assert report["full_flow_complete"] is True
    assert report["state_capture_completeness"] == 1.0
    assert report["acceptance_summary"]["failed"] == 0
    assert report["hess"]["calibration_ids"] == ["test-calibration"]
    assert report["hess"]["force_limit_health"] == "PASS"
    assert report["hess"]["force_limit_hit_fraction"] == 0.0
    assert report["hess"]["authority_fraction_mean"] == pytest.approx(0.15)
    assert report["hess"]["final_acceleration_limit_hit_fraction"] == 0.0
    assert report["phase_metrics"]["CRUISE"]["tracking"]["pitch_error_deg"][
        "rmse"
    ] == pytest.approx(1.0)
    assert (tmp_path / "reports/control_metrics.json").is_file()
    assert (tmp_path / "reports/control_metrics.md").is_file()
    assert (tmp_path / "reports/control_timeseries.csv").is_file()


def test_legacy_audit_reports_missing_bound_state_without_inventing_metrics(
    tmp_path: Path,
) -> None:
    audit = tmp_path / "legacy.jsonl"
    record = _control_record("CLIMB", 1)
    record.pop("control_sample")
    _write_records(audit, [record])

    report = analyze_mission_audit(
        audit, FullMissionConfig.load(CONFIG_PATH), mission_status="PASS"
    )

    assert report["verdict"] == "INSUFFICIENT_STATE_DATA"
    assert report["state_capture_completeness"] == 0.0
    assert report["phase_metrics"]["CLIMB"]["tracking"]["pitch_error_deg"][
        "rmse"
    ] == pytest.approx(1.0)
    assert report["phase_metrics"]["CLIMB"]["tracking"]["airspeed_error_kt"][
        "rmse"
    ] is None
