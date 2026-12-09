"""Run the offline CYKF 26 AST ablation matrix and write reproducible trial data."""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from digital_pilot.ast_presim import (
    AXES,
    COMPARISON_MODELS,
    FIDELITY,
    SEEDS,
    AstTrial,
    AstTrialSample,
    load_benchmark_scenarios,
    run_trial,
    wasserstein_1d,
)

ROOT = Path(__file__).resolve().parents[1]


def _write_trace(directory: Path, trial: AstTrial) -> str:
    condition = trial.condition.replace("/", "-")
    name = f"timeseries/{condition}_{trial.model}_{trial.seed}.csv"
    fields = ["simulation_fidelity", "terminal", *AstTrialSample.model_fields]
    with (directory / name).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for sample in (*trial.samples, trial.terminal_state):
            writer.writerow(
                {
                    "simulation_fidelity": trial.simulation_fidelity,
                    "terminal": sample is trial.terminal_state,
                    **sample.model_dump(mode="json"),
                }
            )
    return name


def _average(values: list[float | None]) -> float | None:
    present = [value for value in values if value is not None]
    return statistics.fmean(present) if present else None


def _aggregate(trials: list[AstTrial]) -> dict[str, Any]:
    metrics = [trial.metrics for trial in trials]
    return {
        "trial_count": len(metrics),
        **{
            key: {
                axis: statistics.fmean(getattr(row, key)[axis] for row in metrics) for axis in AXES
            }
            for key in ("psd_high_freq_ratio", "dwell_median_s", "control_zero_crossing_rate_hz")
        },
        **{
            key: _average([getattr(row, key) for row in metrics])
            for key in (
                "sideslip_rms_deg",
                "ari_cross_correlation",
                "ari_lag_s",
                "trim_step_count",
                "mean_abs_pitch_force_n",
            )
        },
        "max_abs_sideslip_deg": max(
            (r.max_abs_sideslip_deg for r in metrics if r.max_abs_sideslip_deg is not None),
            default=None,
        ),
        "outcomes": dict(Counter(row.outcome for row in metrics)),
        "cross_track_rmse_m": statistics.fmean(row.cross_track_rmse_m for row in metrics),
        "max_abs_cross_track_m": max(row.max_abs_cross_track_m for row in metrics),
        "airspeed_rmse_kt": statistics.fmean(row.airspeed_rmse_kt for row in metrics),
        "glidepath_altitude_rmse_ft": _average([row.glidepath_altitude_rmse_ft for row in metrics]),
        "mean_final_agl_ft": statistics.fmean(row.final_agl_ft for row in metrics),
        "mean_final_abs_cross_m": statistics.fmean(abs(row.final_cross_m) for row in metrics),
        "mean_final_abs_airspeed_error_kt": statistics.fmean(
            abs(row.final_airspeed_error_kt) for row in metrics
        ),
        "mean_touchdown_along_m": _average([row.touchdown_along_m for row in metrics]),
        "mean_touchdown_sink_fpm": _average([row.touchdown_sink_fpm for row in metrics]),
        "mean_throttle_discrete_step_count": statistics.fmean(
            row.throttle_discrete_step_count for row in metrics
        ),
        "go_around_rate": sum(row.go_around_triggered for row in metrics) / len(metrics),
        "mean_go_around_trigger_agl_ft": _average(
            [row.go_around_trigger_agl_ft for row in metrics]
        ),
    }


def _plots(
    directory: Path,
    aggregates: dict[str, dict[str, dict[str, Any]]],
    representatives: dict[str, list[AstTrial]],
) -> bool:
    try:
        import matplotlib

        matplotlib.use("Agg")
        from matplotlib import pyplot as plt
    except ImportError:
        return False

    figure, panels = plt.subplots(2, 3, figsize=(13, 7), layout="constrained")
    for panel, (condition, trials) in zip(panels.flat, representatives.items(), strict=False):
        for trial in trials:
            panel.plot(
                [sample.time_s for sample in trial.samples],
                [sample.cross_m for sample in trial.samples],
                label=trial.model.split("_")[0],
            )
        panel.set(title=condition, xlabel="Time (s)", ylabel="Cross-track error (m)")
    panels.flat[-1].axis("off")
    panels.flat[0].legend(ncol=2)
    figure.savefig(directory / "cross_track_comparison.png", dpi=160)
    plt.close(figure)
    figure, axes = plt.subplots(figsize=(9, 4.5), layout="constrained")
    conditions = list(aggregates)
    for index, model in enumerate(COMPARISON_MODELS):
        x = [position + 0.16 * (index - 2) for position in range(len(conditions))]
        axes.bar(
            x,
            [aggregates[c][model]["mean_throttle_discrete_step_count"] for c in conditions],
            width=0.15,
            label=model.split("_")[0],
        )
    axes.set(
        xticks=range(len(conditions)),
        xticklabels=conditions,
        ylabel="Mean throttle pulses or continuous command updates",
        yscale="symlog",
    )
    axes.legend(ncol=5)
    figure.savefig(directory / "throttle_comparison.png", dpi=160)
    plt.close(figure)
    return True


def _table(aggregates: dict[str, dict[str, dict[str, Any]]]) -> str:
    lines = [
        "# Offline CYKF 26 ablation",
        "",
        "RMSE is computed within each trial and averaged across seeds. Maximum cross-track "
        "is the worst observed seed. Throttle counts are lever pulses for M2–M4 and every "
        "changed command for M0–M1. Touchdown means include every ground contact.",
        "",
        "| Condition | Model | Cross RMSE (m) | Max cross (m) | IAS RMSE (kt) "
        "| Glide RMSE (ft) | Throttle count | Go-around | Touchdown sink (ft/min) | Outcomes |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for condition, models in aggregates.items():
        for model, row in models.items():
            glide = row["glidepath_altitude_rmse_ft"]
            sink = row["mean_touchdown_sink_fpm"]
            outcomes = ", ".join(f"{name} ×{count}" for name, count in row["outcomes"].items())
            lines.append(
                f"| {condition} | {model} | {row['cross_track_rmse_m']:.2f} "
                f"| {row['max_abs_cross_track_m']:.2f} | {row['airspeed_rmse_kt']:.2f} "
                f"| {'—' if glide is None else f'{glide:.1f}'} "
                f"| {row['mean_throttle_discrete_step_count']:.1f} "
                f"| {row['go_around_rate']:.0%} | {'—' if sink is None else f'{sink:.1f}'} "
                f"| {outcomes} |"
            )
    lines.extend(
        [
            "",
            "## 操纵纹理与跨轴协同对照表",
            "",
            "四轴依次为俯仰、滚转、偏航、油门。高频功率取 >1 Hz；驻留为速率低于 "
            "0.002 ratio/s 的连续时段。ARI 正时延表示方向舵滞后。杆力为末段 20% 空中采样的"
            "滤波杆力绝对值均值。破折号表示缺少观测。",
            "",
            "| 工况 | 模型 | 高频占比 | 驻留中位数 (s) | 速率零穿越 (Hz) | "
            "侧滑 RMS / 最大 (°) | ARI 峰 / 时延 (s) | 配平次数 | 杆力 (N) |",
            "|---|---|---|---|---|---|---|---:|---:|",
        ]
    )

    def fmt(v: float | None) -> str:
        return "—" if v is None else f"{v:.3f}"

    for condition, models in aggregates.items():
        for model, row in models.items():
            vectors = [
                " / ".join(fmt(row[k][axis]) for axis in AXES)
                for k in ("psd_high_freq_ratio", "dwell_median_s", "control_zero_crossing_rate_hz")
            ]
            lines.append(
                f"| {condition} | {model} | "
                + " | ".join(vectors)
                + f" | {fmt(row['sideslip_rms_deg'])} / {fmt(row['max_abs_sideslip_deg'])} | "
                f"{fmt(row['ari_cross_correlation'])} / {fmt(row['ari_lag_s'])} | "
                f"{fmt(row['trim_step_count'])} | {fmt(row['mean_abs_pitch_force_n'])} |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seeds", type=int, default=len(SEEDS), help="Number of fixed seed values")
    parser.add_argument("--dt", type=float, choices=(0.02, 0.10), default=0.10)
    args = parser.parse_args()
    if args.seeds <= 0:
        parser.error("--seeds must be positive")
    seeds = (
        *SEEDS[: args.seeds],
        *(SEEDS[-1] + 11 * offset for offset in range(1, args.seeds - len(SEEDS) + 1)),
    )
    directory: Path = args.output_dir
    (directory / "timeseries").mkdir(parents=True, exist_ok=True)
    records = []
    aggregates = {}
    representatives = {}
    scenarios = load_benchmark_scenarios(ROOT)
    for scenario in scenarios:
        trials = {
            model: [run_trial(ROOT, scenario, model, seed=seed, dt_s=args.dt) for seed in seeds]
            for model in COMPARISON_MODELS
        }
        condition = scenario.condition
        aggregates[condition] = {model: _aggregate(rows) for model, rows in trials.items()}
        representatives[condition] = [rows[0] for rows in trials.values()]
        skilled = {trial.seed: trial for trial in trials["M3_DM_4Axis_Skilled"]}
        for rows in trials.values():
            for trial in rows:
                trace = _write_trace(directory, trial)
                dwell = trial.metrics.control_dwell_durations_s
                reference = skilled[trial.seed].metrics.control_dwell_durations_s
                records.append(
                    {
                        **trial.model_dump(mode="json", exclude={"samples"}),
                        "timeseries_csv": trace,
                        "dwell_wasserstein_s_vs_skilled": {
                            axis: (
                                wasserstein_1d(dwell[axis], reference[axis])
                                if dwell[axis] and reference[axis]
                                else None
                            )
                            for axis in AXES
                        },
                    }
                )
    payload = {
        "simulation_fidelity": FIDELITY,
        "runway": "CYKF 26",
        "dt_s": args.dt,
        "seeds": seeds,
        "scenarios": [scenario.model_dump(mode="json") for scenario in scenarios],
        "plots_generated": _plots(directory, aggregates, representatives),
        "aggregates": aggregates,
        "trials": records,
    }
    (directory / "ablation_summary.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (directory / "ablation_table.md").write_text(_table(aggregates), encoding="utf-8")


if __name__ == "__main__":
    main()
