"""Fit or compare turn-lift data from raw runs or archived evidence, without flight approval."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

FT_PER_M = 1 / 0.3048
MPS_PER_KT = 1852 / 3600
GRAVITY_MPS2 = 9.80665


@dataclass
class Flight:
    report: dict[str, Any]
    sha256: str
    rows: list[dict[str, Any]]

    @classmethod
    def load(cls, path: Path) -> Flight:
        if path.is_dir():
            report = json.loads((path / "report.json").read_text(encoding="utf-8"))
            raw = (path / "samples.jsonl").read_bytes()
        else:
            evidence = json.loads(path.read_text(encoding="utf-8"))
            report = evidence["report"]
            raw = gzip.decompress((path.parent / evidence["samples_archive"]).read_bytes())
        return cls(report, hashlib.sha256(raw).hexdigest(), [
            json.loads(line) for line in raw.splitlines()
        ])

    @property
    def config(self) -> dict[str, Any]:
        return self.report["config"]

    def time(self, row: dict[str, Any]) -> float:
        return float(row["elapsed_s"] - self.config["settle_s"])

    @property
    def testing(self) -> list[dict[str, Any]]:
        return [row for row in self.rows if row["testing"]]

    def provenance(self) -> dict[str, Any]:
        return {
            "run_id": self.report["run_id"],
            "status": self.report["status"],
            "samples_sha256": self.sha256,
            "gain_deg_per_g": self.config.get("turn_lift_gain_deg_per_g"),
            "samples": len(self.testing),
        }


def lift_measurement(signals: dict[str, float]) -> tuple[float, float, float]:
    """Use the flight-path normal in the body longitudinal plane near zero sideslip."""
    alpha = signals["aero.angle_of_attack_deg"]
    angle = math.radians(alpha)
    lift = (
        signals["aero.aircraft_upward_force_n"] * math.cos(angle)
        - signals["aero.aircraft_backward_force_n"] * math.sin(angle)
    )
    qbar = 0.5 * signals["aero.air_density_kg_m3"] * (
        signals["airspeed.true_kt"] * MPS_PER_KT
    ) ** 2
    return alpha, lift / qbar, lift / (signals["airframe.mass_kg"] * GRAVITY_MPS2)


def fit_observations(flight: Flight) -> tuple[float, list[dict[str, float]]]:
    hold = float(flight.config["bank_hold_s"])
    plateaus = []
    for i, target in enumerate(flight.config["bank_targets_deg"]):
        window = [
            row for row in flight.testing
            if (i + 1) * hold - 5 <= flight.time(row) < (i + 1) * hold
        ]
        measurements = []
        for row in window:
            try:
                measurements.append(lift_measurement(row["snapshot"]["signals"]))
            except (KeyError, ZeroDivisionError):
                continue
        if measurements:
            alpha, lift_area, lift_g = np.mean(measurements, axis=0)
            plateaus.append({
                "target_bank_deg": target,
                "alpha_deg": float(alpha),
                "lift_over_dynamic_pressure_m2": float(lift_area),
                "lift_over_weight_g": float(lift_g),
                "samples": len(measurements),
            })
    straight = [p for p in plateaus if p["target_bank_deg"] == 0]
    alpha_0 = float(np.mean([p["alpha_deg"] for p in straight]))
    lift_0 = float(np.mean([p["lift_over_dynamic_pressure_m2"] for p in straight]))
    for p in plateaus:
        p["delta_alpha_deg"] = p["alpha_deg"] - alpha_0
        p["delta_lift_over_dynamic_pressure_m2"] = p["lift_over_dynamic_pressure_m2"] - lift_0
    return lift_0, plateaus


def fit_gain(flights: list[Flight]) -> dict[str, Any]:
    fits = [fit_observations(flight) for flight in flights]
    lift_0 = float(np.mean([entry[0] for entry in fits]))
    points = [point for _, plateaus in fits for point in plateaus]
    x = np.array([p["delta_alpha_deg"] for p in points])
    y = np.array([p["delta_lift_over_dynamic_pressure_m2"] for p in points])
    xx = float(x @ x)
    slope = float(x @ y) / xx if xx else 0.0
    return {
        "method": "plateau means, each run centered on its own straight plateaus; fit through zero",
        "gain_deg_per_g": lift_0 / slope if slope else None,
        "slope_m2_per_deg": slope,
        "baseline_lift_over_dynamic_pressure_m2": lift_0,
        "fit_rmse_m2": float(np.sqrt(np.mean((y - slope * x) ** 2))),
        "runs": [flight.provenance() | {"plateaus": fit[1]}
                 for flight, fit in zip(flights, fits, strict=True)],
    }


def fit_report(flights: list[Flight]) -> dict[str, Any]:
    result = fit_gain(flights)
    if len(flights) > 1:
        holdouts = []
        for index, flight in enumerate(flights):
            trained = fit_gain(flights[:index] + flights[index + 1:])
            _, observed = fit_observations(flight)
            error = [
                p["delta_lift_over_dynamic_pressure_m2"]
                - trained["slope_m2_per_deg"] * p["delta_alpha_deg"]
                for p in observed if p["target_bank_deg"]
            ]
            holdouts.append(flight.provenance() | {
                "trained_gain_deg_per_g": trained["gain_deg_per_g"],
                "held_out_turn_rmse_m2": float(np.sqrt(np.mean(np.square(error)))),
            })
        result["holdout_by_run"] = holdouts
    return result


def transitions(flight: Flight) -> list[tuple[int, float, str]]:
    if flight.config.get("navigation") is None:
        hold = float(flight.config["bank_hold_s"])
        return [
            (index, index * hold, "exit" if target == 0 else f"enter_{target:+g}")
            for index, target in enumerate(flight.config["bank_targets_deg"]) if index > 0
        ]
    segments = {}
    for row in flight.testing:
        nav = row["navigation"]
        index = nav["segment_index"]
        segments.setdefault(index, (index, nav["segment_start_s"], "navigation"))
    return list(segments.values())


def transition_metrics(flight: Flight, start: float) -> dict[str, float] | None:
    """Estimate the trend from the 5 s before the command and describe the next 8 s."""
    times = np.array([flight.time(row) - start for row in flight.rows])
    before = (-5 <= times) & (times < 0)
    after = (0 <= times) & (times < 8)
    if before.sum() < 2 or not after.any() or not (times <= -5).any() or not (times >= 8).any():
        return None
    height = np.array([
        row["snapshot"]["signals"]["altitude.geometric_msl_m"] * FT_PER_M for row in flight.rows
    ])
    slope, intercept = np.polyfit(times[before], height[before], 1)
    residual = height[after] - (slope * times[after] + intercept)
    weights = np.array([row["sample_dt_s"] for row in flight.rows])[after]
    window = [r["snapshot"]["signals"] for r, selected in zip(flight.rows, after, strict=True)
              if selected]
    return {
        "pretrend_fpm": float(slope * 60),
        "height_disturbance_rmse_ft": math.sqrt(float(np.average(residual**2, weights=weights))),
        "peak_height_departure_ft": float(np.max(np.abs(residual))),
        "peak_vertical_speed_fpm": max(abs(s["vertical_speed.fpm"]) for s in window),
        "peak_ias_loss_kt": max(0.0, window[0]["airspeed.indicated_kt"]
                                - min(s["airspeed.indicated_kt"] for s in window)),
    }


def summarize(flight: Flight) -> dict[str, Any]:
    rows = flight.testing
    samples = [row["snapshot"]["signals"] for row in rows]
    return flight.provenance() | {
        "max_altitude_error_ft": max(
            abs(s["altitude.msl_ft"] - flight.config["altitude_ft"]) for s in samples
        ),
        "peak_ias_loss_kt": samples[0]["airspeed.indicated_kt"] - min(
            s["airspeed.indicated_kt"] for s in samples
        ),
        "max_sample_gap_s": max(r["sample_dt_s"] for r in rows),
        "max_abs_sideslip_deg": max(abs(s["aero.sideslip_deg"]) for s in samples),
        "max_applied_offset_deg": max(
            abs(r["output"]["metadata"]["turn_lift_feedforward"]["applied_offset_deg"])
            for r in rows
        ),
    }


def compare(a: Flight, b: Flight) -> dict[str, Any]:
    b_start = {index: start for index, start, _ in transitions(b)}
    results = []
    for index, start, kind in transitions(a):
        if index not in b_start:
            continue
        control = transition_metrics(a, start)
        candidate = transition_metrics(b, b_start[index])
        if control is None or candidate is None:
            continue
        results.append({
            "index": index, "kind": kind, "a": control, "b": candidate,
            "b_minus_a": {key: candidate[key] - value for key, value in control.items()},
        })
    return {"a": summarize(a), "b": summarize(b), "transitions": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("method", choices=("fit", "compare"))
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    flights = [Flight.load(path) for path in args.runs]
    result = fit_report(flights) if args.method == "fit" else compare(*flights)
    output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    main()
