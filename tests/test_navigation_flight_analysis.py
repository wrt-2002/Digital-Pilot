from copy import deepcopy

from digital_pilot.navigation_flight_analysis import analyze_navigation


def fixture(kind="heading_hold"):
    config = {
        "test_s": 140,
        "navigation": {"kind": kind, "heading_offsets_deg": [15, 0, -15, 0], "heading_hold_s": 35},
    }
    rows = []
    for i in range(1400):
        index = min(int(i / 350), 3)
        target = (359 + config["navigation"]["heading_offsets_deg"][index]) % 360
        rows.append(
            {
                "test_time_s": i / 10,
                "sample_dt_s": 0.1,
                "navigation": {
                    "kind": kind,
                    "segment_index": index,
                    "segment_start_s": index * 35,
                    "target_heading_magnetic_deg": target,
                },
                "snapshot": {"signals": {"navigation.heading_deg": target}},
                "output": {
                    "metadata": {
                        "hess_roll": {
                            "active": True,
                            "composition": "direct",
                            "requested_mode": kind,
                            "error_deg": 0.1,
                            "reference_deg": 2,
                            "core_advanced_s": 0.1,
                            "force_limit_duration_s": 0,
                            "maximum_continuous_force_limit_s": 0,
                        }
                    }
                },
            }
        )
    result = {
        "run_status": "COMPLETED_MEASUREMENTS",
        "cleanup_errors": [],
        "authority_state": "RELEASED",
        "state_metrics": {
            "pitch_tracking_rmse_deg": 0.1,
            "maximum_altitude_error_ft": 20,
            "maximum_airspeed_loss_kt": 1,
            "maximum_sideslip_deg": 0.5,
            "roll_readback_max_error": 0,
        },
    }
    return rows, config, result


def test_heading_wrap_passes_but_late_error_and_missing_segment_fail():
    rows, config, result = fixture()
    assert analyze_navigation(rows, config, deepcopy(result))["accepted"]
    rows[-10]["snapshot"]["signals"]["navigation.heading_deg"] += 3
    assert not analyze_navigation(rows, config, deepcopy(result))["accepted"]
    assert not analyze_navigation(rows[:600], config, deepcopy(result))["accepted"]


def test_path_requires_all_three_legs_and_track_convergence():
    rows, config, result = fixture("path_follow")
    config["test_s"] = 120
    rows = rows[:1200]
    for i, row in enumerate(rows):
        index = min(int(i / 400), 2)
        row["navigation"].update(
            segment_index=index,
            segment_start_s=index * 40,
            cross_track_m=3,
            course_error_deg=1,
            along_track_m=1700,
            leg_length_m=1600,
        )
    assert analyze_navigation(rows, config, deepcopy(result))["accepted"]
    for row in rows[-100:]:
        row["navigation"]["cross_track_m"] = 12
    assert not analyze_navigation(rows, config, deepcopy(result))["accepted"]
