"""Run paired offline 1B/2B stress trials on a crosswind × gust grid."""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

from digital_pilot.ast_presim import (
    ABLATION_MODELS,
    COMPARISON_MODELS,
    FIDELITY,
    SEEDS,
    load_benchmark_scenarios,
)
from digital_pilot.ast_wind_envelope import evaluate_wind_cell

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seeds", type=int, default=2)
    parser.add_argument("--crosswind", nargs="+", type=float, default=[0, 4, 8, 12, 16])
    parser.add_argument("--gust", nargs="+", type=float, default=[0, 3, 6, 9])
    parser.add_argument("--models", nargs="+", choices=ABLATION_MODELS, default=COMPARISON_MODELS)
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 1))
    args = parser.parse_args()
    if args.seeds <= 0 or args.workers <= 0:
        parser.error("Seed and worker counts must be positive")
    seeds = tuple(SEEDS[0] + 11 * i for i in range(args.seeds))
    scenarios = [
        s for s in load_benchmark_scenarios(ROOT) if s.condition in ("1B", "2B/recoverable")
    ]
    tasks = list(product([ROOT], scenarios, args.models, args.crosswind, args.gust, [seeds]))
    with ProcessPoolExecutor(max_workers=min(len(tasks), args.workers)) as pool:
        cells = list(pool.map(evaluate_wind_cell, *zip(*tasks, strict=True)))
    definition = (
        "Success = qualified climb, landing or completed go-around. Go-around rate counts "
        "triggers. Touchdown sink includes all contacts. Crosswind is from the right on "
        "1B and left on 2B; ground preview saturates at 15 kt."
    )
    doc = {
        "simulation_fidelity": FIDELITY,
        "definition": definition,
        "seeds": seeds,
        "cells": [cell.model_dump(mode="json") for cell in cells],
    }
    directory = args.output_dir
    directory.mkdir(exist_ok=True, parents=True)
    (directory / "wind_envelope_summary.json").write_text(
        json.dumps(doc, indent=2, allow_nan=False), encoding="utf-8"
    )
    lines = [
        "# Offline wind envelope",
        "",
        definition,
        "",
        "| Condition | Model | Crosswind (kt) | Gust (kt) | Success | Max cross (m) | "
        "Go-around | Contacts | Sink (ft/min) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for c in cells:
        sink = "—" if c.mean_touchdown_sink_fpm is None else f"{c.mean_touchdown_sink_fpm:.1f}"
        lines.append(
            f"| {c.condition} | {c.model} | {c.crosswind_kt:g} | {c.gust_kt:g} | "
            f"{c.success_rate:.0%} | {c.max_abs_cross_track_m:.2f} | {c.go_around_rate:.0%} | "
            f"{c.touchdown_count} | {sink} |"
        )
    (directory / "wind_envelope_table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
