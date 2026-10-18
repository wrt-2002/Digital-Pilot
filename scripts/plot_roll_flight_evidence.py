"""Render archived X-Plane bank steps and coupled pitch/height responses (matplotlib)."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path

import matplotlib.pyplot as plt


def samples(path: Path) -> tuple[dict, list[dict]]:
    evidence = json.loads(path.read_text(encoding="utf-8"))
    raw = gzip.decompress((path.parent / evidence["samples_archive"]).read_bytes())
    if hashlib.sha256(raw).hexdigest() != evidence["samples_sha256"]:
        raise ValueError("Flight evidence hash mismatch")
    rows = [json.loads(line) for line in raw.splitlines()]
    return evidence, [row for row in rows if row["testing"]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hess", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    evidence, rows = samples(args.hess)
    _, baseline = samples(args.baseline)
    fig, axes = plt.subplots(3, 1, figsize=(12, 9), sharex=True, layout="constrained")
    time = [r["test_time_s"] for r in rows]
    axes[0].step(
        time,
        [r["target_bank_deg"] for r in rows],
        where="post",
        color="#333333",
        linestyle="--",
        label="Raw bank target",
    )
    axes[0].plot(
        time,
        [r["output"]["metadata"]["hess_roll"]["reference_deg"] for r in rows],
        color="#d97706",
        label="Shaped reference",
    )
    for data, label, color in (
        (rows, "Hess roll", "#0369a1"),
        (baseline, "Legacy roll (original path)", "#7c3aed"),
    ):
        t = [r["test_time_s"] for r in data]
        axes[0].plot(
            t,
            [r["snapshot"]["signals"]["attitude.roll_deg"] for r in data],
            color=color,
            label=label,
        )
        axes[1].plot(
            t,
            [r["output"]["metadata"]["tracking_error_deg"] for r in data],
            color=color,
            label=label,
        )
        axes[2].plot(
            t,
            [r["snapshot"]["signals"]["altitude.msl_ft"] - 4000 for r in data],
            color=color,
            label=label,
        )
    for ax, ylabel in zip(
        axes, ["Bank (deg)", "Pitch tracking error (deg)", "Altitude error (ft)"], strict=True
    ):
        ax.set_ylabel(ylabel)
        ax.grid(alpha=0.2)
        ax.legend(loc="upper left", ncol=2, fontsize=9)
    axes[2].set_xlabel("Time after roll activation (simulator seconds)")
    axes[0].set_xlim(0, 64)
    fig.suptitle(
        "X-Plane 11 / C172SP: live roll steps, unchanged Hess 1.3 pitch\n"
        + evidence["report"]["run_id"]
        + " vs original roll path",
        fontsize=13,
    )
    fig.savefig(args.output, dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    main()
