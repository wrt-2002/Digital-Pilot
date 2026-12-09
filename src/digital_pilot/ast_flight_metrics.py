"""Read-only AST desktop audit replay. Run with python -m digital_pilot.ast_flight_metrics."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from digital_pilot.ast_presim import (
    AXES,
    CYKF_26,
    ControlSample,
    ControlTextureMetrics,
    control_texture_metrics,
)
from digital_pilot.control.perceptual_gate import SPMContract, finite_number

FLIGHT_PHASES = {"TAKEOFF_ROLL", "ROTATE", "INITIAL_CLIMB", "APPROACH", "FLARE", "GO_AROUND"}


class FlightTextureReport(SPMContract):
    model_id: str | None
    run_id: str | None = None
    operation: str | None = None
    audit_sha256: str | None = None
    sample_count: int
    uniform_sample_count: int
    dt_s: float
    metrics: ControlTextureMetrics
    pitch_high_freq_ratio: float | None = None
    high_freq_ratio_by_axis: dict[str, float] | None = None
    pitch_rate_rms_deg_s: float | None = None
    cross_track_rmse_m: float | None = None
    ias_rmse_kt: float | None = None
    observation_count: int = 0
    touchdown_sink_fpm: float | None = None
    terminal_gate: str | None = None
    terminal_reason: str | None = None


def _rms(values: list[float]) -> float | None:
    return math.sqrt(sum(x * x for x in values) / len(values)) if values else None


def read_flight_metrics(path: Path, dt_s: float = 0.10) -> FlightTextureReport:
    """Replay commands actually sent, using simulator time and a zero-order hold."""
    dt = finite_number(dt_s, "dt_s")
    if dt <= 0:
        raise ValueError("dt_s must be positive")
    samples: list[ControlSample] = []
    snapshot: dict[str, Any] = {}
    intent: dict[str, Any] = {}
    model_id = None
    run_id = None
    operation = None
    armed = False
    observations: list[dict[str, Any]] = []
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for line in stream:
            digest.update(line)
            row = json.loads(line)
            if row.get("model_id") is not None:
                if model_id is not None and model_id != row["model_id"]:
                    raise ValueError("Mixed model IDs in one flight")
                model_id = row["model_id"]
            event = row["event"]
            if event == "started":
                run_id = row.get("run_id")
                operation = row.get("operation")
            elif event == "observation":
                snapshot = row["snapshot"]
                if armed:
                    observations.append(snapshot["signals"])
            elif event == "write_sent" and row["phase"] == "APPROACH_ARMING":
                armed = True
            elif event == "safety_neutral_sent":
                armed = False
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
                if not armed:
                    observations.append(signals)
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
    # Paper tracking errors use measured states, including the last (possibly rejected)
    # approach observation. The common nominal final approach reference is 65 KIAS.
    rates = [s["rates.pitch_deg_s"] for s in observations if "rates.pitch_deg_s" in s]
    cross = [
        CYKF_26.to_runway_frame(s["position.latitude_deg"], s["position.longitude_deg"])[1]
        for s in observations
        if "position.latitude_deg" in s and "position.longitude_deg" in s
    ]
    errors = [
        s["airspeed.indicated_kt"] - 65.0
        for s in observations
        if operation in ("2A", "2B_LANDING") and "airspeed.indicated_kt" in s
    ]
    gate = reason = touchdown = None
    sidecar = path.with_name("report.json")
    if run_id and sidecar.is_file():
        report = json.loads(sidecar.read_text(encoding="utf-8"))
        if report["run_id"] != run_id or report["audit_sha256"] != digest.hexdigest():
            raise ValueError("Terminal report does not match this flight audit")
        gate, reason = report["status"], report.get("error")
        touchdown = report.get("measurements", {}).get("touchdown_sink_fpm")
        if touchdown is None and operation == "2B_LANDING" and len(observations) >= 2:
            previous, last = observations[-2:]
            if not previous["airframe.on_ground"] and last["airframe.on_ground"]:
                touchdown = max(0.0, -previous["vertical_speed.fpm"], -last["vertical_speed.fpm"])
    return FlightTextureReport(
        run_id=run_id,
        operation=operation,
        audit_sha256=digest.hexdigest(),
        pitch_high_freq_ratio=metrics.psd_high_freq_ratio["pitch"],
        high_freq_ratio_by_axis=metrics.psd_high_freq_ratio,
        pitch_rate_rms_deg_s=_rms(rates) if len(rates) == len(observations) else None,
        cross_track_rmse_m=_rms(cross) if len(cross) == len(observations) else None,
        ias_rmse_kt=_rms(errors) if len(errors) == len(observations) else None,
        observation_count=len(observations),
        touchdown_sink_fpm=touchdown,
        terminal_gate=gate,
        terminal_reason=reason,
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
