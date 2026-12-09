"""Export reproducible AST paper figures from completed benchmark runs."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from digital_pilot.ast_flight_metrics import read_flight_metrics
from digital_pilot.ast_presim import AXES, COMPARISON_MODELS
from digital_pilot.control.stability_analysis import StabilityCase, loop_frequency_response


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def bode(plt, stability):
    omega = np.array(stability["frequency_rad_s"])
    fig, axes = plt.subplots(2, 3, figsize=(11, 5.5), layout="constrained", sharex=True)
    for col, (axis, profiles) in enumerate(stability["summaries"].items()):
        for name, row in profiles.items():
            case = StabilityCase.model_validate(row["configuration"])
            response = loop_frequency_response(case, omega)
            axes[0, col].semilogx(omega, 20 * np.log10(abs(response)), label=name)
            axes[1, col].semilogx(omega, np.unwrap(np.angle(response)) * 180 / np.pi)
        axes[0, col].set(title=axis.title(), ylabel="Open-loop gain (dB)")
        axes[1, col].set(xlabel="Frequency (rad/s)", ylabel="Phase (deg)")
        axes[0, col].axhline(0, color="0.5", ls=":", lw=0.8)
        axes[1, col].axhline(-180, color="0.5", ls=":", lw=0.8)
    axes[0, 0].legend()
    return fig


def pio(plt, stability):
    fig, axes = plt.subplots(2, 3, figsize=(12, 6), layout="constrained", sharex=True, sharey=True)
    for col, (axis, grid) in enumerate(stability["alpha_scan"].items()):
        points = grid["points"]
        ts = np.unique([p["scan_interval_s"] for p in points])
        alpha = np.unique([p["alpha_m"] for p in points])
        for row, profile in enumerate(("skilled", "novice")):
            ax = axes[row, col]
            curves = {}
            for field in ("phase_margin_deg", "closed_loop_peak_resonance_db"):
                curves[field] = (
                    np.array([p[profile][field] for p in points], dtype=float)
                    .reshape(len(ts), len(alpha))
                    .T
                )
            peaks = curves["closed_loop_peak_resonance_db"]
            img = ax.contourf(
                ts, alpha, peaks, levels=np.arange(-12, 31, 3), extend="both", cmap="viridis"
            )
            for field, value, color, style in (
                ("phase_margin_deg", 0, "white", "--"),
                ("closed_loop_peak_resonance_db", 6, "orange", "-"),
            ):
                z = curves[field]
                valid = z[np.isfinite(z)]
                if valid.size and valid.min() < value < valid.max():
                    ax.contour(
                        ts,
                        alpha,
                        np.ma.masked_invalid(z),
                        levels=[value],
                        colors=color,
                        linestyles=style,
                        linewidths=1.6,
                    )
            ax.set(title=f"{axis.title()} / {profile}", xlabel="Scan interval (s)", ylabel="αm")
    fig.colorbar(img, ax=axes, label="Closed-loop peak (dB)")
    fig.suptitle("PIO boundaries   ·   dashed white: PM = 0°   ·   orange: peak = 6 dB")
    return fig


def trajectories(plt, ablation, directory):
    fig, axes = plt.subplots(2, 1, figsize=(9, 6), layout="constrained")
    for trial in ablation["trials"]:
        if trial["condition"] != "2A" or trial["seed"] != ablation["seeds"][0]:
            continue
        with (directory / trial["timeseries_csv"]).open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        columns = {
            field: [float(r[field]) for r in rows]
            for field in ("along_m", "cross_m", "time_s", "throttle")
        }
        label = trial["model"].split("_")[0]
        axes[0].plot(columns["along_m"], columns["cross_m"], label=label)
        axes[1].step(columns["time_s"], columns["throttle"], where="post", label=label)
    axes[0].set(
        xlabel="Along runway (m)",
        ylabel="Cross-track (m)",
        title=f"2A high-energy recovery   ·   seed {ablation['seeds'][0]}",
    )
    axes[1].set(xlabel="Time (s)", ylabel="Throttle command (ratio)")
    axes[0].legend(ncols=5)
    return fig


def welch_density(values, dt, nfft=256):
    """One-sided, Hann-windowed density (ratio²/Hz) on a common frequency grid."""
    x = np.asarray(values, dtype=float)
    length = min(nfft, len(x))
    window = np.hanning(length) if length > 2 else np.ones(length)
    starts = range(0, len(x) - length + 1, max(1, length // 2))
    density = np.zeros(nfft // 2 + 1)
    for start in starts:
        segment = x[start : start + length] - x[start]
        fft = np.fft.rfft((segment - segment.mean()) * window, nfft)
        density += abs(fft) ** 2
    density *= dt / (np.dot(window, window) * len(starts))
    density[1 : (nfft + 1) // 2] *= 2
    return np.fft.rfftfreq(nfft, dt), density


def texture(plt, ablation, directory):
    fig, panels = plt.subplots(2, 4, figsize=(14, 6), layout="constrained")
    for model in COMPARISON_MODELS:
        trials = [t for t in ablation["trials"] if t["model"] == model and t["condition"] == "2A"]
        traces = []
        for trial in trials:
            with (directory / trial["timeseries_csv"]).open(encoding="utf-8", newline="") as f:
                traces.append([r for r in csv.DictReader(f) if r["terminal"] != "True"])
        metrics = [t["metrics"] for t in trials]
        for col, axis in enumerate(AXES):
            spectra = []
            for rows in traces:
                hz, power = welch_density([float(r[axis]) for r in rows], ablation["dt_s"])
                spectra.append(power)
            db = 10 * np.log10(np.maximum(np.mean(spectra, axis=0), 1e-14))
            panels[0, col].plot(hz[1:], db[1:], label=model.split("_")[0])
            dwells = sorted(d for m in metrics for d in m["control_dwell_durations_s"][axis])
            if dwells:
                panels[1, col].step(
                    dwells, np.arange(1, len(dwells) + 1) / len(dwells), where="post"
                )
            else:
                panels[1, col].plot([], [])  # keep model colors aligned
    for col, axis in enumerate(AXES):
        panels[0, col].set(
            title=axis.title(),
            xlabel="Frequency (Hz)",
            ylabel="PSD (dB re 1 ratio²/Hz)",
            xscale="log",
        )
        panels[0, col].axvline(1.0, ls=":", color="0.55", lw=0.8)
        panels[1, col].set(xlabel="Hold duration (s)", ylabel="Empirical CDF", xscale="log")
    panels[0, 0].legend(fontsize=8)
    fig.suptitle("2A control spectra and hold durations across paired seeds")
    return fig


def wind_map(plt, wind):
    cells = wind["cells"]
    models = list(dict.fromkeys(c["model"] for c in cells))
    fig, panels = plt.subplots(
        2, len(models), squeeze=False, figsize=(3 * len(models), 6), layout="constrained"
    )
    for i, condition in enumerate(("1B", "2B")):
        for j, model in enumerate(models):
            rows = [c for c in cells if c["condition"] == condition and c["model"] == model]
            x = sorted({c["crosswind_kt"] for c in rows})
            y = sorted({c["gust_kt"] for c in rows})
            rates = {(c["crosswind_kt"], c["gust_kt"]): c["success_rate"] for c in rows}
            img = panels[i, j].imshow(
                [[rates[a, b] for a in x] for b in y],
                origin="lower",
                vmin=0,
                vmax=1,
                cmap="cividis",
                aspect="auto",
            )
            panels[i, j].set(
                xticks=range(len(x)),
                xticklabels=x,
                yticks=range(len(y)),
                yticklabels=y,
                title=f"{condition} / {model.split('_')[0]}",
                xlabel="Crosswind (kt)",
                ylabel="Gust (kt)",
            )
    fig.colorbar(img, ax=panels, label="Qualified endpoint fraction")
    fig.suptitle("1B: climb completed     ·     2B: qualified landing or completed go-around")
    return fig


def desktop_comparison(plt, directory, ablation):
    sessions = sorted(
        {p.parent for name in ("flight.jsonl", "report.json") for p in directory.rglob(name)}
    )
    if not sessions:
        raise ValueError(f"No AST flight logs or reports in {directory}")
    fig, (panel, outcomes) = plt.subplots(
        1, 2, figsize=(12, 5), layout="constrained", width_ratios=(2, 1)
    )
    statuses = {}
    records = []
    baseline_labels = set()
    for session in sessions:
        path = session / "flight.jsonl"
        report_path = session / "report.json"
        report = read(report_path) if report_path.exists() else {}
        if report:
            label = f"{report.get('model_id') or 'legacy'} / {report.get('status', 'unknown')}"
            statuses[label] = statuses.get(label, 0) + 1
        record = {k: report.get(k) for k in ("operation", "status", "model_id", "measurements")}
        if not path.exists():
            records.append({**record, "report": str(report_path), "metrics": None})
            continue
        try:
            result = read_flight_metrics(path)
        except ValueError as exc:
            if str(exc) != "No flight-phase commands were sent":
                raise
            records.append({**record, "audit": str(path), "metrics": None, "reason": str(exc)})
            continue
        if result.model_id and report.get("model_id", result.model_id) != result.model_id:
            raise ValueError(f"Conflicting model IDs in {path.parent}")
        model = result.model_id or report.get("model_id")
        label = f"{path.parent.name} · {model or 'legacy'} · {report.get('status', 'unknown')}"
        panel.plot(AXES, [result.metrics.psd_high_freq_ratio[a] for a in AXES], ".-", label=label)
        scenario = {"2B_LANDING": "2B/recoverable", "2B": "2B/go_around_boundary"}.get(
            report.get("operation"), report.get("operation")
        )
        row = ablation["aggregates"].get(scenario, {}).get(model)
        if row and (scenario, model) not in baseline_labels:
            panel.plot(
                AXES,
                [row["psd_high_freq_ratio"][a] for a in AXES],
                "--",
                label=f"Offline {scenario} · {model}",
            )
            baseline_labels.add((scenario, model))
        records.append(
            {
                "audit": str(path),
                **record,
                **result.model_dump(mode="json"),
                "model_id": model,
            }
        )
    panel.set(ylabel="Power above 1 Hz / total AC power", ylim=(-0.02, 1.02))
    if panel.lines:
        panel.legend(fontsize=8)
    else:
        panel.set_visible(False)
    if statuses:
        outcomes.barh(list(statuses), list(statuses.values()))
        outcomes.set(xlabel="Reported sessions")
    else:
        outcomes.set_visible(False)
    return fig, records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("stability", "ablation", "wind", "output"):
        parser.add_argument(f"--{field}-dir", type=Path, required=True)
    parser.add_argument("--xplane-dir", type=Path)
    args = parser.parse_args()
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    status = {"plots_generated": False, "files": []}
    try:
        import matplotlib

        matplotlib.use("Agg")
        from matplotlib import pyplot as plt
    except ImportError:
        status["reason"] = "matplotlib unavailable"
    else:
        stability = read(args.stability_dir / "stability_summary.json")
        ablation = read(args.ablation_dir / "ablation_summary.json")
        wind = read(args.wind_dir / "wind_envelope_summary.json")
        figures = {
            "bode": bode(plt, stability),
            "pio": pio(plt, stability),
            "trajectory_throttle": trajectories(plt, ablation, args.ablation_dir),
            "control_texture": texture(plt, ablation, args.ablation_dir),
            "wind_envelope": wind_map(plt, wind),
        }
        if args.xplane_dir:
            figures["desktop_comparison"], records = desktop_comparison(
                plt, args.xplane_dir, ablation
            )
            (out / "desktop_metrics.json").write_text(
                json.dumps(records, indent=2, allow_nan=False), encoding="utf-8"
            )
        for name, fig in figures.items():
            for ext in ("png", "pdf"):
                filename = f"{name}.{ext}"
                fig.savefig(out / filename, dpi=300)
                status["files"].append(filename)
            plt.close(fig)
        status["plots_generated"] = True
    message = json.dumps(status, indent=2)
    (out / "figure_status.json").write_text(message + "\n", encoding="utf-8")
    print(message)


if __name__ == "__main__":
    main()
