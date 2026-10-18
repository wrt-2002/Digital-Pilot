"""Offline roll engineering models; never a substitute for X-Plane identification."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from digital_pilot.control.hess_roll import HessRollControlModel, RollOutputComposer
from digital_pilot.control.lateral_guidance import LateralGuidance
from digital_pilot.control.roll_config import HessRollManifest, LateralIntent
from digital_pilot.types import AircraftStateSnapshot


def identify_roll_response(rows: list[dict[str, float]]) -> dict[str, Any]:
    """Fit p_dot = a*p + b*u + c; u is a measured yoke ratio, not aileron degrees.

    First 75% trains; last 25% independently evaluates one-step rate prediction.
    This local SISO fit cannot establish Dutch-roll or spiral-mode stability.
    """
    if len(rows) < 80:
        raise ValueError("Identification requires at least 80 recorded samples")
    values = np.asarray([[r[k] for k in ("time_s", "roll_rate_deg_s", "roll_input")]
                         for r in rows], dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("Identification samples must be finite")
    dt = np.diff(values[:, 0])
    if np.any(dt <= 0) or np.any(dt > .3):
        raise ValueError("Identification requires continuous, ordered samples within 0.3 s")
    if np.max(np.abs(values[:, 2])) > .4:
        raise ValueError("Identification input exceeds the experimental roll envelope")
    x = np.column_stack((values[:-1, 1], values[:-1, 2], np.ones(len(dt))))
    y = np.diff(values[:, 1]) / dt
    split = int(len(x) * .75)
    if np.ptp(x[:split, 1]) < .04 or np.ptp(x[split:, 1]) < .04:
        raise ValueError("Both training and validation need independently excited roll input")
    coefficients, _, rank, singular = np.linalg.lstsq(x[:split], y[:split], rcond=None)
    if rank < 3 or singular[0] / singular[-1] > 1e5:
        raise ValueError("Roll identification is ill-conditioned")
    a, b, bias = map(float, coefficients)
    if a >= 0 or abs(b) < .01:
        raise ValueError("No stable, controllable first-order roll response identified")
    residual = y[split:] - x[split:] @ coefficients
    variance = float(np.sum((y[split:] - np.mean(y[split:])) ** 2))
    score = 1 - float(residual @ residual) / variance if variance > 1e-12 else None
    return {
        "model": "p_dot_deg_s2 = a_per_s*p_deg_s + b_deg_s2_per_ratio*u + bias_deg_s2",
        "a_per_s": a, "b_deg_s2_per_ratio": b, "bias_deg_s2": bias,
        "time_constant_s": -1 / a, "steady_rate_gain_deg_s_per_ratio": -b / a,
        "input_sign": 1 if b > 0 else -1,
        "training_samples": split, "validation_samples": len(x) - split,
        "validation_r_squared": score,
        "validation_one_step_rate_rmse_deg_s": float(np.sqrt(np.mean(
            (residual * dt[split:]) ** 2))),
        "status": "CANDIDATE_REQUIRES_REVIEW",
        "limitation": "No automatic force mapping, calibration approval, or coupled lateral model.",
    }


def run_offline_roll_case(
    manifest: HessRollManifest, *, speed_kt: float = 90, sample_period_s: float = .1,
) -> dict[str, Any]:
    """Coordinated, small-angle synthetic plant: p_dot = -2*p + 30*u at 90 kt.

    Gain scales with V^2 and damping with V. These coefficients are deliberately
    synthetic, not Laminar C172 aerodynamic data. Integrate the plant at <= 0.01 s.
    """
    if not 55 <= speed_kt <= 130 or not .02 <= sample_period_s <= .2:
        raise ValueError("Unsupported offline test envelope")
    model = HessRollControlModel(manifest)
    guide = LateralGuidance(manifest.guidance)
    composer = RollOutputComposer(manifest.execution)
    phi = rate = 0.0
    records: list[dict[str, Any]] = []
    targets = (0., 5., -5., 10., 0.)
    for i in range(1, int(120 / sample_period_s) + 1):
        time_s = i * sample_period_s
        segment = min(int((time_s - 1e-9) / 24), 4)
        target = targets[segment]
        snapshot = AircraftStateSnapshot(
            aircraft_id="synthetic-roll-plant", source="fixture", sequence=i,
            simulator_time_s=time_s, signals={"attitude.roll_deg": phi,
                "rates.roll_deg_s": rate, "aero.sideslip_deg": 0.0},
        )
        reference = guide.step(LateralIntent(mode="bank_hold", bank_deg=target),
                               snapshot, sample_period_s)
        raw, trace = model.step(reference.reference_deg, snapshot, sample_period_s)
        legacy = max(-.4, min(.4, .05 * (reference.reference_deg - phi) - .015 * rate))
        command, limits = composer.step(raw, legacy, sample_period_s)
        substeps = math.ceil(sample_period_s / .01)
        h = sample_period_s / substeps
        for _ in range(substeps):
            rate += (-2 * speed_kt / 90 * rate + 30 * (speed_kt / 90)**2 * command) * h
            phi += rate * h
        records.append({"time_s": time_s, "target_deg": target, "actual_deg": phi,
                        "command": command, "trace": trace, "limits": limits,
                        "steady": time_s - segment * 24 >= 19})
    steady = [r["target_deg"] - r["actual_deg"] for r in records if r["steady"]]
    rmse = math.sqrt(sum(e * e for e in steady) / len(steady))
    fraction = (sum(r["trace"]["force_limit_duration_s"] for r in records)
                / sum(r["trace"]["core_advanced_s"] for r in records))
    maximum = max(abs(r["actual_deg"]) for r in records)
    return {
        "evidence_type": "synthetic_offline_only", "network_write_packets": 0,
        "speed_kt": speed_kt, "sample_period_s": sample_period_s,
        "composition": manifest.execution.composition,
        "manifest_hash": manifest.configuration_hash,
        "steady_bank_rmse_deg": rmse, "maximum_abs_bank_deg": maximum,
        "force_limit_fraction": fraction,
        "passed": rmse <= 1 and maximum <= 20 and fraction <= .1,
        "criteria": {"steady_bank_rmse_deg_max": 1, "abs_bank_deg_max": 20,
                     "force_limit_fraction_max": .1},
        "limitation": "Synthetic plant PASS is not X-Plane calibration or flight validation.",
        "samples": records,
    }
