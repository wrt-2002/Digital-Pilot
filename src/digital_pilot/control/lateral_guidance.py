"""Explicit bank references from heading or a local, true-north route leg."""

from __future__ import annotations

import math
from dataclasses import dataclass

from digital_pilot.control.lateral_state import number, wrapped_degrees
from digital_pilot.control.roll_config import GeoPoint, LateralGuidanceConfig, LateralIntent
from digital_pilot.types import AircraftStateSnapshot


def clip(value: float, limit: float) -> float:
    return max(-limit, min(limit, value))


def north_east(origin: GeoPoint, point: GeoPoint) -> tuple[float, float]:
    """Local tangent approximation for airport-scale legs; longitude wraps at 180."""
    north = math.radians(point.latitude_deg - origin.latitude_deg) * 6371000.0
    east = math.radians(wrapped_degrees(point.longitude_deg, origin.longitude_deg)) * (
        6371000.0 * math.cos(math.radians(origin.latitude_deg))
    )
    return north, east


@dataclass(frozen=True)
class BankReference:
    mode: str
    raw_deg: float
    bounded_deg: float
    reference_deg: float
    amplitude_limited: bool
    rate_limited: bool
    heading_error_deg: float | None = None
    cross_track_m: float | None = None
    course_error_deg: float | None = None
    lateral_acceleration_mps2: float | None = None


class LateralGuidance:
    def __init__(self, config: LateralGuidanceConfig) -> None:
        self.config = config
        self.reset()

    def reset(self) -> None:
        self.filtered: float | None = None
        self.reference: float | None = None

    def step(
        self, intent: LateralIntent, snapshot: AircraftStateSnapshot, dt_s: float,
        *, approach: bool = False,
    ) -> BankReference:
        if not math.isfinite(dt_s) or dt_s <= 0:
            raise ValueError("Lateral guidance needs a positive finite timestep")
        actual = number(snapshot, "attitude.roll_deg")
        cfg = self.config
        heading_error = cross = course_error = acceleration = None
        if intent.mode == "wings_level":
            raw = 0.0
        elif intent.mode == "bank_hold":
            assert intent.bank_deg is not None
            raw = intent.bank_deg
        else:
            tas_kt = number(snapshot, "airspeed.true_kt")
            if tas_kt < cfg.minimum_tas_kt:
                raise ValueError("True airspeed below lateral guidance operating range")
            if intent.mode == "heading_hold":
                assert intent.heading_magnetic_deg is not None
                heading_error = wrapped_degrees(
                    intent.heading_magnetic_deg, number(snapshot, "navigation.heading_deg")
                )
                turn_rate = math.radians(clip(
                    cfg.heading_gain_per_s * heading_error, cfg.turn_rate_limit_deg_s
                ))
                acceleration = tas_kt * 0.5144444444 * turn_rate
            else:
                acceleration, cross, course_error = self._path_acceleration(intent, snapshot)
            raw = math.degrees(math.atan2(acceleration, 9.80665))
        limit = min(cfg.bank_limit_deg, cfg.approach_bank_limit_deg) if approach else (
            cfg.bank_limit_deg
        )
        bounded = clip(raw, limit)
        if self.reference is None:
            self.reference = actual
            self.filtered = actual
        assert self.filtered is not None
        self.filtered += -math.expm1(-dt_s / cfg.reference_tau_s) * (bounded - self.filtered)
        delta = self.filtered - self.reference
        limited_delta = clip(delta, cfg.reference_rate_deg_s * dt_s)
        self.reference = clip(self.reference + limited_delta, limit)
        return BankReference(
            mode=intent.mode, raw_deg=raw, bounded_deg=bounded,
            reference_deg=self.reference, amplitude_limited=abs(raw - bounded) > 1e-12,
            rate_limited=abs(delta - limited_delta) > 1e-12,
            heading_error_deg=heading_error, cross_track_m=cross,
            course_error_deg=course_error, lateral_acceleration_mps2=acceleration,
        )

    def _path_acceleration(
        self, intent: LateralIntent, snapshot: AircraftStateSnapshot,
    ) -> tuple[float, float, float]:
        assert intent.leg_start is not None and intent.leg_end is not None
        cfg = self.config
        dn, de = north_east(intent.leg_start, intent.leg_end)
        length = math.hypot(dn, de)
        if not 1 <= length <= 100000:
            raise ValueError("Lateral leg must be between 1 m and 100 km")
        tn, te = dn / length, de / length
        n, e = north_east(intent.leg_start, GeoPoint(
            latitude_deg=number(snapshot, "position.latitude_deg"),
            longitude_deg=number(snapshot, "position.longitude_deg"),
        ))
        speed = number(snapshot, "ground.speed_mps")
        if speed < cfg.minimum_groundspeed_mps:
            raise ValueError("Ground track is invalid at low groundspeed")
        track = number(snapshot, "navigation.track_true_deg")
        wind_angle = wrapped_degrees(number(snapshot, "navigation.heading_true_deg"), track)
        if abs(wind_angle) > cfg.maximum_wind_angle_deg:
            raise ValueError("Wind correction exceeds lateral guidance operating range")
        along = tn * n + te * e
        cross = tn * e - te * n  # positive is right of the directed leg
        lookahead = max(cfg.minimum_lookahead_m, cfg.lookahead_time_s * speed)
        # Continue along the terminal tangent; mission logic owns leg switching.
        ahead = max(0.0, along) + lookahead
        aim_n, aim_e = ahead * tn - n, ahead * te - e
        distance = math.hypot(aim_n, aim_e)
        bearing = math.degrees(math.atan2(aim_e, aim_n))
        eta = math.radians(clip(wrapped_degrees(bearing, track), 90))
        acceleration = 2 * speed**2 / distance * math.sin(eta)
        # Ground-normal projection under steady horizontal wind and coordinated flight.
        acceleration /= math.cos(math.radians(wind_angle))
        course = math.degrees(math.atan2(te, tn))
        return acceleration, cross, wrapped_degrees(course, track)
