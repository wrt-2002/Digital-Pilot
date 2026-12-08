"""Read-only AST desktop audit replay. Run with python -m digital_pilot.ast_flight_metrics."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from digital_pilot.ast_presim import (
    AXES,
    ControlSample,
    ControlTextureMetrics,
    control_texture_metrics,
)
from digital_pilot.control.perceptual_gate import SPMContract, finite_number

FLIGHT_PHASES = {"TAKEOFF_ROLL", "ROTATE", "INITIAL_CLIMB", "APPROACH", "FLARE", "GO_AROUND"}


class FlightTextureReport(SPMContract):
    model_id: str | None
    sample_count: int
    uniform_sample_count: int
    dt_s: float
    metrics: ControlTextureMetrics


def read_flight_metrics(path: Path, dt_s: float = 0.10) -> FlightTextureReport:
    """Replay commands actually sent, using simulator time and a zero-order hold."""
    dt = finite_number(dt_s, "dt_s")
    if dt <= 0:
        raise ValueError("dt_s must be positive")
    samples: list[ControlSample] = []
    snapshot: dict[str, Any] = {}
    intent: dict[str, Any] = {}
    model_id = None
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row.get("model_id") is not None:
                if model_id is not None and model_id != row["model_id"]:
                    raise ValueError("Mixed model IDs in one flight")
                model_id = row["model_id"]
            event = row["event"]
            if event == "observation":
                snapshot = row["snapshot"]
            elif event == "write_intent":
                intent = row
            elif event == "write_sent" and row["phase"] in FLIGHT_PHASES:
                sequence = row["snapshot_sequence"]
                if (
                    sequence != snapshot.get("sequence")
                    or sequence != intent.get("snapshot_sequence")
                    or row["command"] != intent["command"]
                ):
                    raise ValueError("Flight write has no matching observation and intent")
                signals = snapshot["signals"]
                energy = intent.get("trace", {}).get("dm_4axis_spm", {}).get("energy", {})
                sample = ControlSample(
                    time_s=signals["simulator.time_s"],
                    on_ground=signals["airframe.on_ground"],
                    sideslip_deg=signals["aero.sideslip_deg"],
                    **dict(zip(AXES, row["command"], strict=True)),
                    trim_step=energy.get("recommended_trim_delta_ratio", 0),
                    filtered_pitch_force_n=energy.get("filtered_pitch_force_n"),
                )
                if samples and not 0 < sample.time_s - samples[-1].time_s <= 0.30001:
                    raise ValueError("Discontinuous simulator clock in flight commands")
                samples.append(sample)
                intent = {}
    if not samples:
        raise ValueError("No flight-phase commands were sent")
    times = np.array([s.time_s - samples[0].time_s for s in samples])
    grid = np.arange(int(np.floor((times[-1] + 1e-9) / dt)) + 1) * dt
    indices = np.searchsorted(times, grid + 1e-9, side="right") - 1
    uniform = [samples[i] for i in indices]
    metrics = control_texture_metrics(uniform, dt)
    # Count native discrete events exactly once even when clocks jitter.
    metrics = metrics.model_copy(update={"trim_step_count": sum(s.trim_step != 0 for s in samples)})
    return FlightTextureReport(
        model_id=model_id,
        sample_count=len(samples),
        uniform_sample_count=len(uniform),
        dt_s=dt,
        metrics=metrics,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("flight_jsonl", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = read_flight_metrics(args.flight_jsonl).model_dump_json(indent=2)
    if args.output:
        args.output.write_text(result + "\n", encoding="utf-8")
    else:
        print(result)


if __name__ == "__main__":
    main()
