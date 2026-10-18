"""Fixed, auditable navigation scenarios for bounded live lateral experiments."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import Field, model_validator

from digital_pilot.control.lateral_guidance import north_east
from digital_pilot.control.lateral_state import number, wrapped_degrees
from digital_pilot.control.roll_config import GeoPoint, LateralIntent, RollContract
from digital_pilot.types import AircraftStateSnapshot

NAVIGATION_ACCEPTANCE = {
    "tail_window_s": 5.0,
    "heading_tail_mae_deg": 1.0,
    "heading_tail_rmse_deg": 1.5,
    "heading_capture_band_deg": 2.0,
    "heading_capture_time_s": 25.0,
    "heading_overshoot_deg": 2.0,
    "path_tail_cross_rmse_m": 10.0,
    "path_tail_course_rmse_deg": 3.0,
    "path_capture_band_m": 10.0,
    "path_capture_time_s": 35.0,
    "maximum_cross_track_m": 150.0,
    "bank_reference_rmse_deg": 1.0,
    "maximum_reference_bank_deg": 10.0,
    "pitch_tracking_rmse_deg": 1.0,
    "maximum_altitude_error_ft": 100.0,
    "maximum_airspeed_loss_kt": 5.0,
    "maximum_sideslip_deg": 5.0,
    "force_limit_fraction": 0.05,
    "maximum_continuous_force_limit_s": 0.5,
}


class NavigationScenarioConfig(RollContract):
    kind: Literal["heading_hold", "path_follow"]
    initial_true_heading_deg: float = Field(default=65, ge=0, lt=360)
    heading_offsets_deg: tuple[float, ...] = (15, 0, -15, 0)
    heading_hold_s: float = Field(default=35, ge=30, le=45)
    initial_cross_track_m: float = Field(default=75, ge=-100, le=100)
    leg_length_m: float = Field(default=1600, ge=1400, le=2200)
    leg_turns_deg: tuple[float, ...] = (10, -10)

    @model_validator(mode="after")
    def bounded_scenario(self) -> NavigationScenarioConfig:
        if not self.heading_offsets_deg or any(abs(v) > 15 for v in self.heading_offsets_deg):
            raise ValueError("Initial heading trials require offsets within +/-15 degrees")
        if len(self.leg_turns_deg) != 2 or any(abs(v) > 10 for v in self.leg_turns_deg):
            raise ValueError("Path trial requires three legs with turns within +/-10 degrees")
        return self


def offset_point(origin: GeoPoint, north_m: float, east_m: float) -> GeoPoint:
    return GeoPoint(
        latitude_deg=origin.latitude_deg + math.degrees(north_m / 6371000),
        longitude_deg=(
            origin.longitude_deg
            + math.degrees(east_m / (6371000 * math.cos(math.radians(origin.latitude_deg))))
            + 180
        )
        % 360
        - 180,
    )


class NavigationScenario:
    def __init__(self, config: NavigationScenarioConfig) -> None:
        self.config = config
        self.heading_origin: float | None = None
        self.points: list[GeoPoint] = []
        self.leg_index = 0
        self.segment_start_s = 0.0

    def initialize(self, snapshot: AircraftStateSnapshot) -> None:
        self.heading_origin = number(snapshot, "navigation.heading_deg")
        origin = GeoPoint(
            latitude_deg=number(snapshot, "position.latitude_deg"),
            longitude_deg=number(snapshot, "position.longitude_deg"),
        )
        heading = math.radians(number(snapshot, "navigation.heading_true_deg"))
        # Place a fixed route alongside the observed aircraft; no state writes.
        c, s = math.cos(heading), math.sin(heading)
        cross = self.config.initial_cross_track_m
        start = offset_point(origin, -150 * c + cross * s, -150 * s - cross * c)
        self.points = [start]
        for turn in (0.0, *self.config.leg_turns_deg):
            heading += math.radians(turn)
            self.points.append(
                offset_point(
                    self.points[-1],
                    self.config.leg_length_m * math.cos(heading),
                    self.config.leg_length_m * math.sin(heading),
                )
            )

    def step(
        self, snapshot: AircraftStateSnapshot, elapsed_s: float
    ) -> tuple[LateralIntent, dict[str, Any]]:
        if self.heading_origin is None:
            self.initialize(snapshot)
        cfg = self.config
        assert self.heading_origin is not None
        if cfg.kind == "heading_hold":
            index = min(int(elapsed_s / cfg.heading_hold_s), len(cfg.heading_offsets_deg) - 1)
            target = (self.heading_origin + cfg.heading_offsets_deg[index]) % 360
            return LateralIntent(mode=cfg.kind, heading_magnetic_deg=target), {
                "kind": cfg.kind,
                "segment_index": index,
                "segment_start_s": index * cfg.heading_hold_s,
                "target_heading_magnetic_deg": target,
                "heading_origin_deg": self.heading_origin,
                "heading_error_deg": wrapped_degrees(
                    target, number(snapshot, "navigation.heading_deg")
                ),
            }
        current = GeoPoint(
            latitude_deg=number(snapshot, "position.latitude_deg"),
            longitude_deg=number(snapshot, "position.longitude_deg"),
        )
        switched = False
        while True:
            start, end = self.points[self.leg_index : self.leg_index + 2]
            dn, de = north_east(start, end)
            n, e = north_east(start, current)
            length = math.hypot(dn, de)
            along, cross = (dn * n + de * e) / length, (dn * e - de * n) / length
            if along < length or self.leg_index == len(self.points) - 2:
                break
            if abs(cross) > 100:
                raise RuntimeError("Path endpoint crossed outside the 100 m capture gate")
            self.leg_index += 1
            self.segment_start_s = elapsed_s
            switched = True
        return LateralIntent(mode=cfg.kind, leg_start=start, leg_end=end), {
            "kind": cfg.kind,
            "segment_index": self.leg_index,
            "segment_start_s": self.segment_start_s,
            "leg_switched": switched,
            "along_track_m": along,
            "cross_track_m": cross,
            "leg_length_m": length,
            "course_error_deg": wrapped_degrees(
                math.degrees(math.atan2(de, dn)), number(snapshot, "navigation.track_true_deg")
            ),
            "route_points": [point.model_dump() for point in self.points],
        }
