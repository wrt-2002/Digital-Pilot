"""Time-weighted lateral diagnostics, separate from pitch and shadow observations."""

from __future__ import annotations

import math
from typing import Any


def finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def weighted(key: str, *, rms: bool = False) -> float | None:
        pairs = [(finite(row.get(key)), row["sample_dt_s"]) for row in rows]
        valid = [(value, dt) for value, dt in pairs if value is not None]
        duration = sum(dt for _, dt in valid)
        if not duration:
            return None
        mean = sum((v * v if rms else v) * dt for v, dt in valid) / duration
        return math.sqrt(mean) if rms else mean

    def maximum(key: str) -> float | None:
        values = [value for row in rows if (value := finite(row.get(key))) is not None]
        return max((abs(v) for v in values), default=None)

    def fraction(key: str) -> float | None:
        valid = [row for row in rows if isinstance(row.get(key), bool)]
        duration = sum(row["sample_dt_s"] for row in valid)
        return sum(row["sample_dt_s"] for row in valid if row[key]) / duration if duration else None

    exact = [(finite(r.get("force_limit_duration_s")), finite(r.get("core_advanced_s")))
             for r in rows]
    exact_valid = [(min(hit, dt), dt) for hit, dt in exact
                   if hit is not None and dt is not None and 0 <= hit <= dt + 1e-9 and dt > 0]
    force_fraction = (
        sum(hit for hit, _ in exact_valid) / sum(dt for _, dt in exact_valid)
        if exact_valid else fraction("force_limit_hit")
    )
    return {
        "samples": len(rows), "observed_duration_s": sum(r["sample_dt_s"] for r in rows),
        "bank_error_rmse_deg": weighted("error_deg", rms=True),
        "bank_error_max_abs_deg": maximum("error_deg"),
        "raw_force_rms_n": weighted("raw_force_n", rms=True),
        "roll_rate_max_abs_deg_s": maximum("roll_rate_deg_s"),
        "sideslip_max_abs_deg": maximum("sideslip_deg"),
        "cross_track_rmse_m": weighted("cross_track_m", rms=True),
        "force_limit_time_fraction": force_fraction,
        "maximum_continuous_force_limit_s": (
            maximum("maximum_continuous_force_limit_s")
            if maximum("maximum_continuous_force_limit_s") is not None
            else maximum("continuous_force_limit_s")
        ),
        "command_rate_max_abs_per_s": maximum("command_rate_per_s"),
        "command_acceleration_max_abs_per_s2": maximum("command_acceleration_per_s2"),
        "amplitude_limit_time_fraction": fraction("amplitude_limit_hit"),
        "rate_limit_time_fraction": fraction("rate_limit_hit"),
        "acceleration_limit_time_fraction": fraction("acceleration_limit_hit"),
        "hard_boundary_override_time_fraction": fraction("hard_boundary_override"),
    }


def analyze_roll_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = {}
    phases: dict[str, list[dict[str, Any]]] = {}
    hashes: set[str] = set()
    rejected = 0
    for record in records:
        if record.get("event_type") != "control_write":
            continue
        control = record.get("control")
        metadata = control.get("metadata") if isinstance(control, dict) else None
        roll = metadata.get("hess_roll") if isinstance(metadata, dict) else None
        if not isinstance(roll, dict) or roll.get("active") is not True:
            continue
        dt = finite(roll.get("sample_dt_s"))
        if dt is None or not 0 < dt <= 1 or finite(roll.get("error_deg")) is None:
            rejected += 1
            continue
        row = dict(roll)
        guidance = row.get("guidance")
        row["cross_track_m"] = guidance.get("cross_track_m") if isinstance(guidance, dict) else None
        composition = str(row.get("composition", "unknown"))
        groups.setdefault(composition, []).append(row)
        phases.setdefault(f"{record.get('phase')}/{composition}", []).append(row)
        if isinstance(row.get("configuration_hash"), str):
            hashes.add(row["configuration_hash"])
    return {
        "status": "OBSERVATIONS_ONLY" if groups else "NOT_EVALUATED",
        "configuration_hashes": sorted(hashes), "invalid_samples": rejected,
        "by_composition": {name: _summarize(rows) for name, rows in groups.items()},
        "by_phase": {name: _summarize(rows) for name, rows in phases.items()},
        "weighting": "sample_dt_s; sampled values held over their control interval",
        "limitation": "Shadow errors are hypothetical; these diagnostics do not grant flight PASS.",
    }
