"""Predeclared heading/leg acceptance using actual airborne state and simulator time."""

from __future__ import annotations

import math
from typing import Any

from digital_pilot.control.lateral_state import wrapped_degrees
from digital_pilot.navigation_flight import NAVIGATION_ACCEPTANCE


def mean(rows: list[dict[str, Any]], values: list[float]) -> float:
    weights = [r["sample_dt_s"] for r in rows]
    return float(sum(w * v for w, v in zip(weights, values, strict=True)) / sum(weights))


def rms(rows: list[dict[str, Any]], values: list[float]) -> float:
    return math.sqrt(mean(rows, [v * v for v in values]))


def analyze_navigation(
    rows: list[dict[str, Any]], config: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    limits = NAVIGATION_ACCEPTANCE
    nav = config["navigation"]
    if any(not r.get("navigation") or not r["output"]["metadata"].get("hess_roll") for r in rows):
        raise ValueError("Navigation evidence lacks intent or Hess trace")
    lateral = [r["output"]["metadata"]["hess_roll"] for r in rows]
    states = result["state_metrics"]
    states.pop("raw_target_tracking_rmse_deg", None)
    states["bank_reference_rmse_deg"] = rms(rows, [r["error_deg"] for r in lateral])
    states["maximum_reference_bank_deg"] = max(abs(r["reference_deg"]) for r in lateral)
    advanced = sum(r["core_advanced_s"] for r in lateral)
    force_fraction = sum(r["force_limit_duration_s"] for r in lateral) / advanced if advanced else 1
    continuous = max(r["maximum_continuous_force_limit_s"] for r in lateral)
    count = len(nav["heading_offsets_deg"]) if nav["kind"] == "heading_hold" else 3
    segments: list[dict[str, Any]] = []
    for index in range(count):
        segment = [r for r in rows if r["navigation"]["segment_index"] == index]
        if not segment:
            segments.append({"index": index, "passed": False, "reason": "missing segment"})
            continue
        start = segment[0]["navigation"]["segment_start_s"]
        end = segment[-1]["test_time_s"]
        tail = [r for r in segment if r["test_time_s"] >= end - limits["tail_window_s"]]
        metric: dict[str, Any] = {"index": index, "start_s": start, "end_s": end}
        if nav["kind"] == "heading_hold":
            errors = [
                wrapped_degrees(
                    r["navigation"]["target_heading_magnetic_deg"],
                    r["snapshot"]["signals"]["navigation.heading_deg"],
                )
                for r in segment
            ]
            tail_errors = errors[-len(tail) :]
            direction = (
                1
                if nav["heading_offsets_deg"][index]
                >= (nav["heading_offsets_deg"][index - 1] if index else 0)
                else -1
            )
            outside = [
                r["test_time_s"]
                for r, error in zip(segment, errors, strict=True)
                if abs(error) > limits["heading_capture_band_deg"]
            ]
            metric.update(
                target_magnetic_deg=segment[0]["navigation"]["target_heading_magnetic_deg"],
                heading_tail_mae_deg=mean(tail, [abs(e) for e in tail_errors]),
                heading_tail_rmse_deg=rms(tail, tail_errors),
                heading_overshoot_deg=max(0.0, max(-direction * e for e in errors)),
                heading_capture_time_s=(
                    max(outside) - start + max(r["sample_dt_s"] for r in segment)
                )
                if outside
                else 0,
            )
            keys = (
                "heading_tail_mae_deg",
                "heading_tail_rmse_deg",
                "heading_overshoot_deg",
                "heading_capture_time_s",
            )
            complete = end >= (index + 1) * nav["heading_hold_s"] - 0.3
        else:
            crosses = [r["navigation"]["cross_track_m"] for r in segment]
            outside = [
                r["test_time_s"]
                for r, cross in zip(segment, crosses, strict=True)
                if abs(cross) > limits["path_capture_band_m"]
            ]
            metric.update(
                initial_cross_track_m=crosses[0],
                maximum_cross_track_m=max(abs(v) for v in crosses),
                path_tail_cross_rmse_m=rms(tail, crosses[-len(tail) :]),
                path_tail_course_rmse_deg=rms(
                    tail, [r["navigation"]["course_error_deg"] for r in tail]
                ),
                path_capture_time_s=(max(outside) - start + max(r["sample_dt_s"] for r in segment))
                if outside
                else 0,
            )
            keys = (
                "maximum_cross_track_m",
                "path_tail_cross_rmse_m",
                "path_tail_course_rmse_deg",
                "path_capture_time_s",
            )
            complete = end - start >= 25
        metric["passed"] = complete and all(metric[k] <= limits[k] for k in keys)
        segments.append(metric)
    checks = {
        k: states[k] <= limits[k]
        for k in (
            "pitch_tracking_rmse_deg",
            "maximum_altitude_error_ft",
            "maximum_airspeed_loss_kt",
            "maximum_sideslip_deg",
            "bank_reference_rmse_deg",
            "maximum_reference_bank_deg",
        )
    }
    checks.update(
        all_navigation_segments=all(s["passed"] for s in segments),
        completed=result["run_status"] == "COMPLETED_MEASUREMENTS" and not result["cleanup_errors"],
        duration_complete=rows[-1]["test_time_s"] >= config["test_s"] - 0.3,
        control_readback=states["roll_readback_max_error"] <= 0.03,
        authority_released=result["authority_state"] == "RELEASED",
        hess_roll_active=all(
            r.get("active") is True
            and r.get("composition") == "direct"
            and r.get("requested_mode") == nav["kind"]
            for r in lateral
        ),
        force_limit_fraction=force_fraction <= limits["force_limit_fraction"],
        maximum_continuous_force_limit_s=(
            continuous <= limits["maximum_continuous_force_limit_s"] + 1e-9
        ),
    )
    if nav["kind"] == "path_follow":
        last = rows[-1]["navigation"]
        checks["route_end_reached"] = (
            last["segment_index"] == 2 and last["along_track_m"] >= last["leg_length_m"]
        )
    result.update(
        criteria=limits,
        segments=segments,
        checks=checks,
        force_limit_fraction=force_fraction,
        maximum_continuous_force_limit_s=continuous,
        accepted=all(checks.values()),
    )
    return result
