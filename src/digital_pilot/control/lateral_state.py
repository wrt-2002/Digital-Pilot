"""Validated semantic signals shared by lateral guidance and roll control."""

from __future__ import annotations

import math

from digital_pilot.types import AircraftStateSnapshot


def number(snapshot: AircraftStateSnapshot, signal: str) -> float:
    value = snapshot.signals.get(signal)
    if signal in snapshot.stale_signals:
        raise ValueError(f"Stale lateral signal: {signal}")
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"Missing numeric lateral signal: {signal}")
    if not math.isfinite(value):
        raise ValueError(f"Non-finite lateral signal: {signal}")
    return float(value)


def on_ground(snapshot: AircraftStateSnapshot) -> bool:
    value = snapshot.signals.get("airframe.on_ground")
    if not isinstance(value, bool) or "airframe.on_ground" in snapshot.stale_signals:
        raise ValueError("Missing valid airframe.on_ground")
    return value


def wrapped_degrees(target: float, actual: float) -> float:
    return (target - actual + 180.0) % 360.0 - 180.0
