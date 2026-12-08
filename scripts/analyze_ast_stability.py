"""Write offline AST structural-pilot frequency analysis and FFT verification."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from digital_pilot.control.stability_analysis import (
    Axis,
    StabilityCase,
    StabilityGridPoint,
    alpha_scan_grid_sweep,
    analyze_stability,
    empirical_describing_function,
    frequency_grid,
    load_stability_cases,
    loop_frequency_response,
    pilot_frequency_response,
    stability_grid_sweep,
)

ROOT = Path(__file__).resolve().parents[1]


def _plots(
    output_dir: Path,
    cases: dict[Axis, tuple[StabilityCase, StabilityCase]],
    grids: dict[Axis, tuple[StabilityGridPoint, ...]],
) -> bool:
    try:
        import matplotlib

        matplotlib.use("Agg")
        from matplotlib import pyplot as plt
    except ImportError:
        return False

    omega = frequency_grid()
    figure, axes = plt.subplots(2, len(cases), figsize=(14, 6), sharex=True, layout="constrained")
    for column, (axis, pair) in enumerate(cases.items()):
        for case in pair:
            loop = loop_frequency_response(case, omega)
            axes[0, column].semilogx(omega, 20 * np.log10(abs(loop)), label=case.proficiency)
            axes[1, column].semilogx(omega, np.degrees(np.unwrap(np.angle(loop))))
        axes[0, column].set(title=axis.title(), ylabel="Open-loop gain (dB)")
        axes[0, column].axhline(0, color="gray", linestyle=":")
        axes[0, column].legend()
        axes[1, column].set(xlabel="Angular frequency (rad/s)", ylabel="Open-loop phase (°)")
        axes[1, column].axhline(-180, color="gray", linestyle=":")
    figure.savefig(output_dir / "bode_novice_vs_skilled.png", dpi=160)
    plt.close(figure)

    figure, axes = plt.subplots(
        len(cases), 2, figsize=(10, 10), sharex=True, sharey=True, layout="constrained"
    )
    for row, (axis, grid) in enumerate(grids.items()):
        scans = np.unique([point.scan_interval_s for point in grid])
        urgency = np.unique([point.urgency for point in grid])
        for column, proficiency in enumerate(("skilled", "novice")):
            margins = np.array(
                [getattr(point, proficiency).phase_margin_deg for point in grid],
                dtype=float,
            ).reshape(scans.size, urgency.size)
            contour = axes[row, column].contourf(
                scans,
                urgency,
                np.ma.masked_invalid(margins.T),
                levels=np.linspace(-90, 150, 25),
                cmap="RdBu",
                extend="both",
            )
            axes[row, column].set(
                title=f"{axis.title()} / {proficiency.title()}",
                xlabel="Scan interval (s)",
                ylabel="Urgency",
            )
    figure.colorbar(contour, ax=axes, label="Phase margin (°)")
    figure.savefig(output_dir / "phase_margin_contour.png", dpi=160)
    plt.close(figure)
    return True


def _fft_check(case: StabilityCase, omega: float) -> dict[str, Any]:
    predicted = complex(pilot_frequency_response(case, np.array([omega]))[0])
    measured = empirical_describing_function(case, omega)
    ratio = measured / predicted
    return {
        "omega_rad_s": omega,
        "analytic_gain_ratio_per_deg": abs(predicted),
        "empirical_gain_ratio_per_deg": abs(measured),
        "gain_residual_db": float(20 * np.log10(abs(ratio))),
        "phase_residual_deg": float(np.angle(ratio, deg=True)),
        "relative_complex_error": abs(ratio - 1),
    }


def _number(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    cases = load_stability_cases(ROOT)
    grids = {axis: stability_grid_sweep(*pair) for axis, pair in cases.items()}
    table = [
        "# AST loop stability at U = 1 and 1° error amplitude",
        "",
        "| Axis | Profile | Scan (s) | Gain crossover (rad/s) | Phase margin (°) "
        "| Phase crossover (rad/s) | Gain margin (dB) | Closed-loop peak (dB) | PIO flag |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    summaries = {}
    for axis, pair in cases.items():
        summaries[axis] = {}
        for case in pair:
            summary = analyze_stability(case)
            summaries[axis][case.proficiency] = {
                "configuration": case.model_dump(mode="json"),
                "configuration_hash": case.configuration_hash,
                "margins": summary.model_dump(mode="json"),
                "empirical_fft": [_fft_check(case, omega) for omega in (np.pi / 2, np.pi)],
            }
            table.append(
                f"| {axis} | {case.proficiency} | {case.scan_interval_s:.2f} "
                f"| {_number(summary.crossover_frequency_rad_s)} "
                f"| {_number(summary.phase_margin_deg)} "
                f"| {_number(summary.phase_crossover_frequency_rad_s)} "
                f"| {_number(summary.gain_margin_db)} "
                f"| {summary.closed_loop_peak_resonance_db:.2f} "
                f"| {'yes' if summary.pio_susceptible else 'no'} |"
            )
    alpha_grids = {axis: alpha_scan_grid_sweep(*pair) for axis, pair in cases.items()}
    table.extend(
        [
            "",
            "## Scan interval and internal-model gain",
            "",
            "Grid flags use PM ≤ 0° or closed-loop peak ≥ 6 dB. Nominal and urgency tables "
            "retain the Phase 3 early-warning threshold (PM < 15° or peak > 6 dB).",
            "",
            "| Axis | Profile | Threshold | Scan (s) | αm |",
            "|---|---|---|---:|---:|",
        ]
    )
    for axis, sweep in alpha_grids.items():
        for point in sweep.boundaries:
            table.append(
                f"| {axis} | {point.proficiency} | {point.criterion} | "
                f"{point.scan_interval_s:.5f} | {point.alpha_m:.5f} |"
            )
    table.extend(
        [
            "",
            "| Axis | Scan (s) | αm | Skilled PM / peak / flag | Novice PM / peak / flag |",
            "|---|---:|---:|---|---|",
        ]
    )
    for axis, sweep in alpha_grids.items():
        for p in sweep.points:
            cells = [
                f"{_number(v.phase_margin_deg)} / {v.closed_loop_peak_resonance_db:.2f} / "
                f"{v.pio_susceptible}"
                for v in (p.skilled, p.novice)
            ]
            table.append(
                f"| {axis} | {p.scan_interval_s:.2f} | {p.alpha_m:.2f} | "
                + " | ".join(cells)
                + " |"
            )
    payload = {
        "alpha_scan": {axis: grid.model_dump(mode="json") for axis, grid in alpha_grids.items()},
        "frequency_rad_s": frequency_grid().tolist(),
        "summaries": summaries,
        "grid": {
            axis: [point.model_dump(mode="json") for point in points]
            for axis, points in grids.items()
        },
        "plots_generated": _plots(output_dir, cases, grids),
        "method": {
            "alpha_scan_flag": "phase margin <= 0 degrees or closed-loop peak >= 6 dB",
            "yaw_plant": (
                "75 kt airborne, frozen track, bank and throttle; "
                "local heading / negative sideslip response"
            ),
            "pitch_plant": "Engineering short-period approximation",
            "roll_plant": "Accepted ID04 roll-rate identification integrated to bank",
            "fft": (
                "Actual perceptual gate and Hess core, deterministic fundamental. "
                "The analytic strategy uses RMS blending and a continuous normalized internal "
                "model. The core switches sample by sample, thresholds the trend, and uses "
                "the discrete internal model and inceptor-force clipping."
            ),
        },
    }
    (output_dir / "stability_summary.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (output_dir / "stability_table.md").write_text("\n".join(table) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
