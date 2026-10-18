"""Predeclared metrics for simulator roll experiments and independent identification."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from digital_pilot.control.roll_validation import identify_roll_response
from digital_pilot.navigation_flight_analysis import analyze_navigation
from digital_pilot.provenance import sha256_file

ROLL_ACCEPTANCE = {
    "tail_window_s": 5.0,
    "tail_bank_mae_deg": 0.5,
    "tail_mean_absolute_bank_bias_deg": 0.5,
    "tail_bank_rmse_deg": 1.0,
    "overshoot_deg": 2.0,
    "settling_band_deg": 1.0,
    "settling_time_s": 5.0,
    "force_limit_fraction": 0.05,
    "maximum_continuous_force_limit_s": 0.5,
    "pitch_tracking_rmse_deg": 1.0,
    "maximum_altitude_error_ft": 100.0,
    "maximum_airspeed_loss_kt": 5.0,
    "maximum_sideslip_deg": 5.0,
}


def _mean(values: list[float], weights: list[float]) -> float:
    return sum(v * w for v, w in zip(values, weights, strict=True)) / sum(weights)


def _rms(values: list[float], weights: list[float]) -> float:
    return math.sqrt(_mean([v * v for v in values], weights))


def analyze_experiment(directory: Path) -> dict[str, Any]:
    report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
    config = report["config"]
    path = directory / "samples.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    rows = [row for row in rows if row["testing"]]
    if not rows:
        raise ValueError("No airborne test samples; setup/warm-up is not identification evidence")
    weights = [float(r["sample_dt_s"]) for r in rows]
    if any(not math.isfinite(dt) or not 0 < dt <= 0.3 for dt in weights):
        raise ValueError("Invalid sample continuity")
    signals = [r["snapshot"]["signals"] for r in rows]
    if any(
        s["simulator.planepath_override"] != 0 or s["simulator.paused"] or s["airframe.on_ground"]
        for s in signals
    ):
        raise ValueError("Frozen/paused/ground samples cannot count as flight evidence")
    tas = [s["airspeed.true_kt"] for s in signals]
    ias = [s["airspeed.indicated_kt"] for s in signals]
    states = {
        "samples": len(rows),
        "maximum_sample_dt_s": max(weights),
        "raw_target_tracking_rmse_deg": _rms(
            [
                r["target_bank_deg"] - s["attitude.roll_deg"]
                for r, s in zip(rows, signals, strict=True)
            ],
            weights,
        )
        if all("target_bank_deg" in r for r in rows)
        else None,
        "minimum_tas_kt": min(tas),
        "maximum_tas_kt": max(tas),
        "minimum_ias_kt": min(ias),
        "maximum_ias_kt": max(ias),
        "maximum_airspeed_loss_kt": max(0.0, ias[0] - min(ias)),
        "maximum_abs_bank_deg": max(abs(s["attitude.roll_deg"]) for s in signals),
        "maximum_roll_rate_deg_s": max(abs(s["rates.roll_deg_s"]) for s in signals),
        "maximum_sideslip_deg": max(abs(s["aero.sideslip_deg"]) for s in signals),
        "maximum_altitude_error_ft": max(
            abs(s["altitude.msl_ft"] - config["altitude_ft"]) for s in signals
        ),
        "pitch_tracking_rmse_deg": _rms(
            [r["output"]["metadata"]["tracking_error_deg"] for r in rows], weights
        ),
        "roll_readback_max_error": max(abs(r["roll_readback"] - r["output"]["roll"]) for r in rows),
    }
    result: dict[str, Any] = {
        "run_id": report["run_id"],
        "run_status": report["status"],
        "source": "xplane_live",
        "samples_sha256": sha256_file(path),
        "configuration": json.loads((directory / "configuration.json").read_text(encoding="utf-8")),
        "state_metrics": states,
        "authority_state": report["authority_state"],
        "cleanup_errors": report["cleanup_errors"],
        "criteria": ROLL_ACCEPTANCE,
    }
    completed = report["status"] == "COMPLETED_MEASUREMENTS" and not report["cleanup_errors"]
    if config["mode"] == "navigation":
        return analyze_navigation(rows, config, result)
    if config["mode"] == "identify":
        fit = identify_roll_response(
            [
                {
                    "time_s": row["snapshot"]["simulator_time_s"],
                    "roll_rate_deg_s": row["snapshot"]["signals"]["rates.roll_deg_s"],
                    # Readback is verified immediately after write; it governs the NEXT interval.
                    "roll_input": row["roll_readback"],
                }
                for row in rows
            ]
        )
        result.update(
            identification=fit,
            accepted=bool(
                completed
                and fit["validation_r_squared"] is not None
                and fit["validation_r_squared"] >= 0.8
                and fit["validation_one_step_rate_rmse_deg_s"] <= 0.2
                and max(tas) - min(tas) <= 10
            ),
        )
        return result
    steps = []
    for index, target in enumerate(config["bank_targets_deg"]):
        start = index * config["bank_hold_s"]
        stop = start + config["bank_hold_s"]
        segment = [r for r in rows if start <= r["test_time_s"] < stop]
        tail = [r for r in segment if r["test_time_s"] >= stop - ROLL_ACCEPTANCE["tail_window_s"]]
        if not tail or tail[-1]["test_time_s"] < stop - 0.3:
            steps.append({"target_deg": target, "passed": False, "reason": "incomplete"})
            continue
        errors = [target - r["snapshot"]["signals"]["attitude.roll_deg"] for r in tail]
        tail_weights = [r["sample_dt_s"] for r in tail]
        outside = [
            r["test_time_s"]
            for r in segment
            if abs(target - r["snapshot"]["signals"]["attitude.roll_deg"])
            > ROLL_ACCEPTANCE["settling_band_deg"]
        ]
        settling = max(outside, default=start) - start
        if outside:
            settling += max(r["sample_dt_s"] for r in segment)
        previous_target = config["bank_targets_deg"][index - 1] if index else 0.0
        direction = 1 if target >= previous_target else -1
        overshoot = max(
            0.0,
            max(
                direction * (r["snapshot"]["signals"]["attitude.roll_deg"] - target)
                for r in segment
            ),
        )
        metrics = {
            "target_deg": target,
            "tail_mean_absolute_bank_bias_deg": abs(_mean(errors, tail_weights)),
            "tail_bank_mae_deg": _mean([abs(e) for e in errors], tail_weights),
            "tail_bank_rmse_deg": _rms(errors, tail_weights),
            "overshoot_deg": overshoot,
            "settling_time_s": settling,
        }
        metrics["passed"] = all(
            metrics[k] <= ROLL_ACCEPTANCE[k]
            for k in (
                "tail_mean_absolute_bank_bias_deg",
                "tail_bank_mae_deg",
                "tail_bank_rmse_deg",
                "overshoot_deg",
                "settling_time_s",
            )
        )
        steps.append(metrics)
    lateral = [
        r["output"]["metadata"]["hess_roll"] for r in rows if "hess_roll" in r["output"]["metadata"]
    ]
    if len(lateral) == len(rows):
        states["shaped_reference_tracking_rmse_deg"] = _rms(
            [r["reference_deg"] - r["actual_deg"] for r in lateral], weights
        )
    advanced = sum(r.get("core_advanced_s", 0) for r in lateral)
    force_fraction = (
        sum(r.get("force_limit_duration_s", 0) for r in lateral) / advanced if advanced else 0
    )
    continuous = max((r.get("maximum_continuous_force_limit_s", 0) for r in lateral), default=0)
    checks = {
        key: states[key] <= ROLL_ACCEPTANCE[key]
        for key in (
            "pitch_tracking_rmse_deg",
            "maximum_altitude_error_ft",
            "maximum_airspeed_loss_kt",
            "maximum_sideslip_deg",
        )
    }
    checks.update(
        force_limit_fraction=force_fraction <= ROLL_ACCEPTANCE["force_limit_fraction"],
        # Fixed 0.02 s accumulation can represent exactly 0.5 as 0.5000000000000001.
        maximum_continuous_force_limit_s=(
            continuous <= ROLL_ACCEPTANCE["maximum_continuous_force_limit_s"] + 1e-9
        ),
        all_bank_steps=all(s["passed"] for s in steps),
        completed=completed,
        authority_released=report["authority_state"] == "RELEASED",
        control_readback=states["roll_readback_max_error"] <= 0.03,
        hess_roll_active=(
            config["mode"] != "validate"
            or (
                len(lateral) == len(rows)
                and all(
                    r.get("active") is True and r.get("composition") == "direct" for r in lateral
                )
                and advanced > 0
            )
        ),
    )
    result.update(
        steps=steps,
        checks=checks,
        force_limit_fraction=force_fraction,
        maximum_continuous_force_limit_s=continuous,
        accepted=all(checks.values()),
    )
    return result
