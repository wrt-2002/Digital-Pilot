from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal, Protocol
from uuid import uuid4

import yaml
from pydantic import Field, model_validator

from digital_pilot import behavior
from digital_pilot.types import (
    AircraftStateSnapshot,
    ControlOutput,
    FlightGuidanceCommand,
    FrozenModel,
    GuidanceTarget,
)

EARTH_RADIUS_M = 6_371_000.0


def _numeric(snapshot: AircraftStateSnapshot, signal: str) -> float:
    value = snapshot.signals.get(signal)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError(f"Required numeric mission signal is unavailable: {signal}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"Required mission signal is non-finite: {signal}")
    return result


def _boolean(snapshot: AircraftStateSnapshot, signal: str) -> bool:
    value = snapshot.signals.get(signal)
    if not isinstance(value, bool):
        raise ValueError(f"Required boolean mission signal is unavailable: {signal}")
    return value


def wrapped_heading_error(target_deg: float, actual_deg: float) -> float:
    return (target_deg - actual_deg + 180.0) % 360.0 - 180.0


def effective_airspeed_kt(snapshot: AircraftStateSnapshot) -> float:
    indicated = _numeric(snapshot, "airspeed.indicated_kt")
    # During an atomic XPC scene handoff, planepath is deliberately frozen.
    # X-Plane then retains stale derived airspeed gauges even though its local
    # velocity vector already represents the reviewed checkpoint.  Use that
    # vector only while the override is positively observed; normal flight
    # never falls back and therefore still exposes genuine airspeed failures.
    override_value = snapshot.signals.get("simulator.planepath_override")
    if (
        isinstance(override_value, int | float)
        and not isinstance(override_value, bool)
        and float(override_value) >= 0.5
        and indicated < 1.0
    ):
        velocity_signals = (
            "velocity.local_x_mps",
            "velocity.local_y_mps",
            "velocity.local_z_mps",
        )
        components: list[float] = []
        for signal in velocity_signals:
            value = snapshot.signals.get(signal)
            if not isinstance(value, int | float) or isinstance(value, bool):
                return indicated
            numeric = float(value)
            if not math.isfinite(numeric):
                return indicated
            components.append(numeric)
        return math.sqrt(sum(value**2 for value in components)) * 1.9438444924
    true_value = snapshot.signals.get("airspeed.true_kt")
    if isinstance(true_value, int | float) and not isinstance(true_value, bool):
        true_airspeed = float(true_value)
        if math.isfinite(true_airspeed) and true_airspeed >= 0.0:
            if indicated < 0.0 or (true_airspeed > 5.0 and indicated < 1.0):
                return true_airspeed
    return indicated


class MissionPhaseState(StrEnum):
    COLD_DARK = "COLD_DARK"
    PREFLIGHT = "PREFLIGHT"
    ENGINE_START = "ENGINE_START"
    BEFORE_TAKEOFF = "BEFORE_TAKEOFF"
    TAKEOFF_ROLL = "TAKEOFF_ROLL"
    ROTATE = "ROTATE"
    INITIAL_CLIMB = "INITIAL_CLIMB"
    CLIMB = "CLIMB"
    LEVEL_OFF = "LEVEL_OFF"
    CRUISE = "CRUISE"
    RETURN = "RETURN"
    DESCENT = "DESCENT"
    APPROACH = "APPROACH"
    FLARE = "FLARE"
    TOUCHDOWN = "TOUCHDOWN"
    ROLLOUT = "ROLLOUT"
    STOP = "STOP"
    AFTER_LANDING = "AFTER_LANDING"
    SHUTDOWN = "SHUTDOWN"
    COMPLETE = "COMPLETE"
    GO_AROUND = "GO_AROUND"
    ABORTED = "ABORTED"


class AbortMode(StrEnum):
    NONE = "NONE"
    HOLD_BRAKES = "HOLD_BRAKES"
    REJECT_TAKEOFF = "REJECT_TAKEOFF"
    GO_AROUND = "GO_AROUND"
    NEUTRALIZE_AND_RELEASE = "NEUTRALIZE_AND_RELEASE"


class SourceReference(FrozenModel):
    source_id: str
    path: str
    section: str
    purpose: str


class RunwayGeometry(FrozenModel):
    runway_id: str
    threshold_lat_deg: float
    threshold_lon_deg: float
    far_end_lat_deg: float
    far_end_lon_deg: float
    elevation_ft: float
    magnetic_heading_deg: float
    width_m: float = Field(gt=0.0)
    source_key: str

    @property
    def true_heading_deg(self) -> float:
        east, north = self._raw_local(self.far_end_lat_deg, self.far_end_lon_deg)
        return math.degrees(math.atan2(east, north)) % 360.0

    @property
    def length_m(self) -> float:
        along, cross = self.to_runway_frame(self.far_end_lat_deg, self.far_end_lon_deg)
        return math.hypot(along, cross)

    def _raw_local(self, latitude_deg: float, longitude_deg: float) -> tuple[float, float]:
        mean_lat_rad = math.radians((latitude_deg + self.threshold_lat_deg) / 2.0)
        east = (
            math.radians(longitude_deg - self.threshold_lon_deg)
            * EARTH_RADIUS_M
            * math.cos(mean_lat_rad)
        )
        north = math.radians(latitude_deg - self.threshold_lat_deg) * EARTH_RADIUS_M
        return east, north

    def to_runway_frame(self, latitude_deg: float, longitude_deg: float) -> tuple[float, float]:
        east, north = self._raw_local(latitude_deg, longitude_deg)
        heading = math.radians(self.true_heading_deg)
        along = east * math.sin(heading) + north * math.cos(heading)
        cross = -east * math.cos(heading) + north * math.sin(heading)
        return along, cross

    def from_runway_frame(self, along_m: float, cross_m: float) -> tuple[float, float]:
        heading = math.radians(self.true_heading_deg)
        east = along_m * math.sin(heading) - cross_m * math.cos(heading)
        north = along_m * math.cos(heading) + cross_m * math.sin(heading)
        latitude = self.threshold_lat_deg + math.degrees(north / EARTH_RADIUS_M)
        mean_lat_rad = math.radians((latitude + self.threshold_lat_deg) / 2.0)
        longitude = self.threshold_lon_deg + math.degrees(
            east / (EARTH_RADIUS_M * math.cos(mean_lat_rad))
        )
        return latitude, longitude

    def bearing_to(
        self,
        latitude_deg: float,
        longitude_deg: float,
        target_latitude_deg: float,
        target_longitude_deg: float,
    ) -> float:
        mean_lat_rad = math.radians((latitude_deg + target_latitude_deg) / 2.0)
        east = (
            math.radians(target_longitude_deg - longitude_deg)
            * EARTH_RADIUS_M
            * math.cos(mean_lat_rad)
        )
        north = math.radians(target_latitude_deg - latitude_deg) * EARTH_RADIUS_M
        true_bearing = math.degrees(math.atan2(east, north)) % 360.0
        magnetic_variation = self.true_heading_deg - self.magnetic_heading_deg
        return (true_bearing - magnetic_variation) % 360.0


class RouteGeometry(FrozenModel):
    outbound_extension_m: float = Field(gt=0.0)
    left_offset_m: float = Field(gt=0.0)
    west_extension_m: float = Field(gt=0.0)
    final_intercept_m: float = Field(gt=0.0)
    waypoint_capture_radius_m: float = Field(gt=0.0)
    final_capture_radius_m: float = Field(gt=0.0)
    source_key: str


class MissionWaypoint(FrozenModel):
    waypoint_id: str
    latitude_deg: float
    longitude_deg: float
    altitude_ft: float
    target_airspeed_kt: float


class MissionRoute(FrozenModel):
    route_id: str
    waypoints: tuple[MissionWaypoint, ...]
    source_key: str

    @classmethod
    def rectangular_return(
        cls,
        runway: RunwayGeometry,
        geometry: RouteGeometry,
        *,
        cruise_altitude_ft: float,
        downwind_altitude_ft: float,
        final_intercept_altitude_ft: float,
        cruise_airspeed_kt: float,
        downwind_airspeed_kt: float,
        approach_airspeed_kt: float,
    ) -> MissionRoute:
        outbound_along = runway.length_m + geometry.outbound_extension_m
        points = (
            ("return.outbound", outbound_along, 0.0, cruise_altitude_ft, cruise_airspeed_kt),
            (
                "return.crosswind",
                outbound_along,
                geometry.left_offset_m,
                cruise_altitude_ft,
                cruise_airspeed_kt,
            ),
            (
                "return.downwind",
                -geometry.west_extension_m,
                geometry.left_offset_m,
                downwind_altitude_ft,
                downwind_airspeed_kt,
            ),
            (
                "return.base",
                -geometry.west_extension_m,
                0.0,
                downwind_altitude_ft,
                approach_airspeed_kt,
            ),
            (
                "return.final",
                -geometry.final_intercept_m,
                0.0,
                final_intercept_altitude_ft,
                approach_airspeed_kt,
            ),
            (
                "runway.threshold",
                0.0,
                0.0,
                runway.elevation_ft,
                approach_airspeed_kt,
            ),
        )
        waypoints = []
        for waypoint_id, along, cross, altitude, airspeed in points:
            latitude, longitude = runway.from_runway_frame(along, cross)
            waypoints.append(
                MissionWaypoint(
                    waypoint_id=waypoint_id,
                    latitude_deg=latitude,
                    longitude_deg=longitude,
                    altitude_ft=altitude,
                    target_airspeed_kt=airspeed,
                )
            )
        return cls(
            route_id="cykf.rwy08.left_rectangular_return",
            waypoints=tuple(waypoints),
            source_key=geometry.source_key,
        )


class ControllerAxisConfig(FrozenModel):
    kp: float = Field(ge=0.0)
    ki: float = Field(ge=0.0)
    kd: float = Field(ge=0.0)
    minimum: float
    maximum: float
    max_rate_per_s: float = Field(gt=0.0)
    integral_minimum: float
    integral_maximum: float
    source_key: str

    @model_validator(mode="after")
    def ordered_limits(self) -> ControllerAxisConfig:
        if self.minimum >= self.maximum:
            raise ValueError("Controller output limits must be ordered")
        if self.integral_minimum >= self.integral_maximum:
            raise ValueError("Controller integral limits must be ordered")
        return self


@dataclass
class RateLimitedPid:
    config: ControllerAxisConfig
    integral: float = 0.0
    previous_error: float | None = None
    previous_output: float = 0.0

    def reset(self, output: float = 0.0) -> None:
        self.integral = 0.0
        self.previous_error = None
        self.previous_output = output

    def update(self, error: float, dt_s: float) -> float:
        if not math.isfinite(error) or not math.isfinite(dt_s) or dt_s <= 0.0:
            raise ValueError("PID input and timestep must be finite and advancing")
        candidate_integral = max(
            self.config.integral_minimum,
            min(self.config.integral_maximum, self.integral + error * dt_s),
        )
        derivative = 0.0 if self.previous_error is None else (error - self.previous_error) / dt_s
        raw = (
            self.config.kp * error
            + self.config.ki * candidate_integral
            + self.config.kd * derivative
        )
        limited = max(self.config.minimum, min(self.config.maximum, raw))
        if (
            math.isclose(raw, limited)
            or (raw > limited and error < 0.0)
            or (raw < limited and error > 0.0)
        ):
            self.integral = candidate_integral
        max_delta = self.config.max_rate_per_s * dt_s
        output = max(
            self.previous_output - max_delta,
            min(self.previous_output + max_delta, limited),
        )
        self.previous_error = error
        self.previous_output = output
        return output


class MissionTargets(FrozenModel):
    rotation_speed_kt: float = Field(gt=0.0)
    climb_speed_kt: float = Field(gt=0.0)
    cruise_speed_kt: float = Field(gt=0.0)
    downwind_speed_kt: float = Field(gt=0.0)
    approach_speed_kt: float = Field(gt=0.0)
    target_altitude_ft: float = Field(gt=0.0)
    runway_heading_deg: float = Field(ge=0.0, lt=360.0)
    rotation_pitch_deg: float
    climb_pitch_min_deg: float
    climb_pitch_max_deg: float
    initial_climb_agl_ft: float = Field(gt=0.0)
    level_tolerance_ft: float = Field(gt=0.0)
    level_vertical_speed_fpm: float = Field(gt=0.0)
    cruise_duration_s: float = Field(gt=0.0)
    downwind_altitude_ft: float = Field(gt=0.0)
    final_intercept_altitude_ft: float = Field(gt=0.0)
    touchdown_target_along_m: float = Field(gt=0.0)
    flare_agl_ft: float = Field(gt=0.0)
    rollout_speed_mps: float = Field(gt=0.0)
    stop_speed_mps: float = Field(gt=0.0)
    maximum_approach_cross_track_m: float = Field(gt=0.0)
    maximum_approach_sink_fpm: float = Field(gt=0.0)
    approach_instability_hold_s: float = Field(gt=0.0, le=10.0)
    maximum_takeoff_cross_track_m: float = Field(gt=0.0)
    maximum_runway_heading_error_deg: float = Field(gt=0.0)
    maximum_bank_deg: float = Field(gt=0.0)
    minimum_airborne_airspeed_kt: float = Field(gt=0.0)
    maximum_normal_airspeed_kt: float = Field(gt=0.0)
    maximum_airborne_sink_fpm: float = Field(gt=0.0)
    takeoff_right_rudder_bias: float = Field(ge=0.0, le=1.0)
    rotate_right_rudder_bias: float = Field(ge=0.0, le=1.0)
    touchdown_brake_ratio: float = Field(ge=0.0, le=1.0)
    slow_rollout_brake_ratio: float = Field(ge=0.0, le=1.0)
    source_keys: dict[str, str]


class LandingDebugCheckpoint(FrozenModel):
    waypoint_id: Literal["return.final"]
    position_tolerance_m: float = Field(gt=0.0, le=1000.0)
    altitude_tolerance_ft: float = Field(gt=0.0, le=500.0)
    airspeed_tolerance_kt: float = Field(gt=0.0, le=20.0)
    heading_tolerance_deg: float = Field(gt=0.0, le=30.0)
    vertical_speed_min_fpm: float
    vertical_speed_max_fpm: float
    maximum_abs_pitch_deg: float = Field(gt=0.0, le=20.0)
    maximum_abs_bank_deg: float = Field(gt=0.0, le=30.0)
    maximum_flap_ratio: float = Field(ge=0.0, le=1.0)
    throttle_minimum: float = Field(ge=0.0, le=1.0)
    throttle_maximum: float = Field(ge=0.0, le=1.0)
    source_key: str

    @model_validator(mode="after")
    def ranges_are_ordered(self) -> LandingDebugCheckpoint:
        if self.vertical_speed_min_fpm > self.vertical_speed_max_fpm:
            raise ValueError("Landing-debug vertical-speed bounds are reversed")
        if self.throttle_minimum > self.throttle_maximum:
            raise ValueError("Landing-debug throttle bounds are reversed")
        return self


class DiscreteFlightAction(FrozenModel):
    kind: Literal["set", "dataref_repeat", "command_hold", "command_repeat", "verify"] = "set"
    action_id: str
    semantic_action: str
    failure_severity: Literal["critical", "advisory"] = "critical"
    dataref: str | None = None
    command: str | None = None
    target_value: float | None = None
    verification_signal: str
    verification_value: float | None = None
    verification_minimum: float | None = None
    verification_maximum: float | None = None
    tolerance: float = Field(ge=0.0)
    hold_seconds: float = Field(default=0.0, ge=0.0, le=30.0)
    command_repeat_interval_s: float = Field(default=0.1, ge=0.05, le=0.5)
    outcome_signal: str | None = None
    outcome_minimum: float | None = None
    outcome_maximum: float | None = None
    stop_when_outcome_reached: bool = False
    hold_transition_delay_s: float = Field(default=0.0, ge=0.0, le=10.0)
    hold_transition_dataref: str | None = None
    hold_transition_target_value: float | None = None
    hold_transition_verification_signal: str | None = None
    hold_transition_tolerance: float = Field(default=0.02, ge=0.0)
    source_key: str

    @model_validator(mode="after")
    def outcome_contract_is_complete(self) -> DiscreteFlightAction:
        if self.kind in {"set", "dataref_repeat"}:
            if self.dataref is None or self.command is not None or self.target_value is None:
                raise ValueError("A DataRef action requires only a DataRef and target value")
            if self.kind == "dataref_repeat":
                if self.hold_seconds <= 0.0 or self.verification_value is None:
                    raise ValueError(
                        "A repeated DataRef action requires a hold time and explicit verification"
                    )
        elif self.kind in {"command_hold", "command_repeat"}:
            if self.command is None or self.dataref is not None or self.hold_seconds <= 0.0:
                raise ValueError("A command action requires only a command and hold time")
            if self.verification_value is None:
                raise ValueError("A command action requires an explicit verification value")
        elif any(item is not None for item in (self.dataref, self.command, self.target_value)):
            raise ValueError("A verify action cannot contain a write target")
        exact = self.verification_value
        if exact is None and self.kind == "set":
            exact = self.target_value
        if (
            exact is None
            and self.verification_minimum is None
            and self.verification_maximum is None
        ):
            raise ValueError("Every action requires an exact or bounded verification")
        if (
            self.verification_minimum is not None
            and self.verification_maximum is not None
            and self.verification_minimum > self.verification_maximum
        ):
            raise ValueError("Action verification bounds are reversed")
        if self.outcome_signal is None and any(
            item is not None for item in (self.outcome_minimum, self.outcome_maximum)
        ):
            raise ValueError("Discrete action outcome bounds require an outcome signal")
        if self.outcome_signal is not None and all(
            item is None for item in (self.outcome_minimum, self.outcome_maximum)
        ):
            raise ValueError("Discrete action outcome requires at least one bound")
        if self.stop_when_outcome_reached and (
            self.kind != "dataref_repeat"
            or self.outcome_signal is None
            or self.outcome_minimum is None
        ):
            raise ValueError("Early repeated-write termination requires a minimum outcome bound")
        if (
            self.outcome_minimum is not None
            and self.outcome_maximum is not None
            and self.outcome_minimum > self.outcome_maximum
        ):
            raise ValueError("Action outcome bounds are reversed")
        transition = (
            self.hold_transition_dataref,
            self.hold_transition_target_value,
            self.hold_transition_verification_signal,
        )
        if any(item is not None for item in transition):
            if self.kind not in {
                "dataref_repeat",
                "command_hold",
                "command_repeat",
            } or any(item is None for item in transition):
                raise ValueError("A hold transition requires a complete repeated-write contract")
            if self.hold_transition_delay_s >= self.hold_seconds:
                raise ValueError("Hold transition delay must be shorter than command hold time")
        return self


class PhaseActionPlan(FrozenModel):
    phase: MissionPhaseState
    actions: tuple[DiscreteFlightAction, ...]


class FullMissionConfig(FrozenModel):
    schema_version: Literal["1.0"]
    config_id: str
    version: str
    aircraft_id: str
    airport_icao: Literal["CYKF"]
    runway: RunwayGeometry
    route_geometry: RouteGeometry
    targets: MissionTargets
    landing_debug_checkpoint: LandingDebugCheckpoint
    pitch_controller: ControllerAxisConfig
    roll_controller: ControllerAxisConfig
    yaw_controller: ControllerAxisConfig
    throttle_controller: ControllerAxisConfig
    phase_actions: tuple[PhaseActionPlan, ...]
    source_references: tuple[SourceReference, ...]
    validation_status: Literal["offline_verified_staged_live_required", "live_validated"]
    maximum_snapshot_age_s: float = Field(gt=0.0, le=2.0)
    maximum_phase_duration_s: float = Field(gt=0.0, le=1800.0)
    control_conflict_threshold: float = Field(gt=0.0, le=1.0)
    control_conflict_hold_s: float = Field(gt=0.0, le=2.0)

    @classmethod
    def load(cls, path: Path) -> FullMissionConfig:
        value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(value, dict):
            raise ValueError("Full-mission configuration must be a mapping")
        return cls.model_validate(value)

    @model_validator(mode="after")
    def sources_and_geometry_are_complete(self) -> FullMissionConfig:
        known_sources = {reference.source_id for reference in self.source_references}
        source_keys = {
            self.runway.source_key,
            self.route_geometry.source_key,
            self.landing_debug_checkpoint.source_key,
            self.pitch_controller.source_key,
            self.roll_controller.source_key,
            self.yaw_controller.source_key,
            self.throttle_controller.source_key,
            *self.targets.source_keys.values(),
            *(action.source_key for plan in self.phase_actions for action in plan.actions),
        }
        if not source_keys.issubset(known_sources):
            missing = sorted(source_keys - known_sources)
            raise ValueError(f"Mission configuration has unresolved source keys: {missing}")
        if self.route_geometry.final_capture_radius_m > self.targets.maximum_approach_cross_track_m:
            raise ValueError(
                "Final capture radius cannot exceed the stable-approach cross-track limit"
            )
        heading_error = wrapped_heading_error(
            self.targets.runway_heading_deg, self.runway.magnetic_heading_deg
        )
        if abs(heading_error) > 1.0:
            raise ValueError("Mission and runway magnetic headings disagree")
        if self.targets.touchdown_target_along_m >= self.runway.length_m:
            raise ValueError("Touchdown target must remain within the runway")
        phases = [plan.phase for plan in self.phase_actions]
        if len(phases) != len(set(phases)):
            raise ValueError("A mission phase may only define one action plan")
        required_phases = {
            MissionPhaseState.PREFLIGHT,
            MissionPhaseState.ENGINE_START,
            MissionPhaseState.BEFORE_TAKEOFF,
            MissionPhaseState.TAKEOFF_ROLL,
            MissionPhaseState.CLIMB,
            MissionPhaseState.CRUISE,
            MissionPhaseState.RETURN,
            MissionPhaseState.DESCENT,
            MissionPhaseState.APPROACH,
            MissionPhaseState.GO_AROUND,
            MissionPhaseState.STOP,
            MissionPhaseState.AFTER_LANDING,
            MissionPhaseState.SHUTDOWN,
        }
        if not required_phases.issubset(set(phases)):
            missing = sorted(phase.value for phase in required_phases - set(phases))
            raise ValueError(f"Mission procedure is missing phase plans: {missing}")
        action_ids = [action.action_id for plan in self.phase_actions for action in plan.actions]
        if len(action_ids) != len(set(action_ids)):
            raise ValueError("Mission procedure action IDs must be globally unique")
        start_ids = [
            action.action_id for action in self.actions_for(MissionPhaseState.ENGINE_START)
        ]
        required_start_order = (
            "start.mixture_cutoff",
            "start.fuel_pump_on",
            "start.prime_rich",
            "start.prime_cutoff",
            "start.fuel_pump_off",
            "start.ignition_both",
            "start.crank_and_advance_mixture",
            "start.oil_pressure_check",
            "start.avionics_on",
        )
        try:
            positions = [start_ids.index(item) for item in required_start_order]
        except ValueError as exc:
            raise ValueError("Engine-start procedure is incomplete") from exc
        if positions != sorted(positions):
            raise ValueError("Engine-start procedure order is unsafe")
        for phase in (
            MissionPhaseState.TAKEOFF_ROLL,
            MissionPhaseState.ROTATE,
            MissionPhaseState.INITIAL_CLIMB,
            MissionPhaseState.CLIMB,
        ):
            if any(
                action.dataref == "sim/cockpit2/controls/elevator_trim"
                for action in self.actions_for(phase)
            ):
                raise ValueError("Paper takeoff and climb phases prohibit trim actions")
        return self

    @property
    def route(self) -> MissionRoute:
        return MissionRoute.rectangular_return(
            self.runway,
            self.route_geometry,
            cruise_altitude_ft=self.targets.target_altitude_ft,
            downwind_altitude_ft=self.targets.downwind_altitude_ft,
            final_intercept_altitude_ft=self.targets.final_intercept_altitude_ft,
            cruise_airspeed_kt=self.targets.cruise_speed_kt,
            downwind_airspeed_kt=self.targets.downwind_speed_kt,
            approach_airspeed_kt=self.targets.approach_speed_kt,
        )

    def actions_for(self, phase: MissionPhaseState) -> tuple[DiscreteFlightAction, ...]:
        plan = next((item for item in self.phase_actions if item.phase is phase), None)
        return () if plan is None else plan.actions


class MissionGuidance(FrozenModel):
    phase: MissionPhaseState
    target_heading_deg: float
    target_airspeed_kt: float
    target_altitude_ft: float | None
    target_pitch_deg: float
    target_roll_deg: float
    target_throttle: float
    route_waypoint_id: str | None = None
    source_rule_id: str

    def to_flight_guidance(
        self,
        snapshot: AircraftStateSnapshot,
        *,
        valid_for_s: float,
    ) -> FlightGuidanceCommand:
        """Bind mission semantics to the exact aircraft-state sample that produced them."""

        return FlightGuidanceCommand(
            target=GuidanceTarget(
                heading_deg=self.target_heading_deg,
                airspeed_kt=self.target_airspeed_kt,
                altitude_ft=self.target_altitude_ft,
                pitch_deg=self.target_pitch_deg,
                roll_deg=self.target_roll_deg,
            ),
            reason=f"full-mission guidance for {self.phase.value}",
            source_rule_id=self.source_rule_id,
            sop_step_id=self.route_waypoint_id,
            phase=self.phase.value,
            source="full_mission_cognition",
            created_at=snapshot.timestamp,
            simulator_time_s=snapshot.simulator_time_s,
            valid_for_s=valid_for_s,
            aircraft_id=snapshot.aircraft_id,
            aircraft_identity_token=snapshot.aircraft_identity_token,
        )


class CognitiveMissionTrace(FrozenModel):
    trace_id: str
    snapshot_sequence: int
    phase: MissionPhaseState
    perceptual_evidence: dict[str, float | bool]
    attended_signals: tuple[str, ...]
    memory_retrievals: tuple[str, ...]
    production_rule_id: str
    selection_reason: str
    workload: float = Field(ge=0.0, le=1.0)
    guidance: MissionGuidance


class CognitiveMissionCoordinator:
    """QN-ACTR-inspired mission trace producer for every closed-loop cycle."""

    PHASE_ATTENTION: dict[MissionPhaseState, tuple[str, ...]] = {
        MissionPhaseState.PREFLIGHT: (
            "fuel.total_lb",
            "controls.parking_brake_ratio",
            "doors.cabin_open",
        ),
        MissionPhaseState.ENGINE_START: ("engine.rpm", "engine.oil_pressure_psi"),
        MissionPhaseState.BEFORE_TAKEOFF: (
            "engine.rpm",
            "navigation.heading_deg",
            "controls.parking_brake_ratio",
        ),
        MissionPhaseState.TAKEOFF_ROLL: (
            "airspeed.effective_kt",
            "navigation.heading_deg",
            "engine.rpm",
        ),
        MissionPhaseState.ROTATE: ("airspeed.effective_kt", "attitude.pitch_deg"),
        MissionPhaseState.INITIAL_CLIMB: (
            "altitude.agl_ft",
            "airspeed.effective_kt",
            "attitude.pitch_deg",
        ),
        MissionPhaseState.CLIMB: (
            "altitude.msl_ft",
            "airspeed.effective_kt",
            "navigation.heading_deg",
        ),
        MissionPhaseState.LEVEL_OFF: ("altitude.msl_ft", "vertical_speed.fpm"),
        MissionPhaseState.CRUISE: (
            "altitude.msl_ft",
            "airspeed.effective_kt",
            "navigation.heading_deg",
        ),
        MissionPhaseState.RETURN: (
            "position.latitude_deg",
            "position.longitude_deg",
            "navigation.heading_deg",
        ),
        MissionPhaseState.DESCENT: (
            "altitude.msl_ft",
            "vertical_speed.fpm",
            "airspeed.effective_kt",
        ),
        MissionPhaseState.APPROACH: (
            "altitude.agl_ft",
            "airspeed.effective_kt",
            "vertical_speed.fpm",
        ),
        MissionPhaseState.FLARE: (
            "altitude.agl_ft",
            "attitude.pitch_deg",
            "vertical_speed.fpm",
        ),
        MissionPhaseState.TOUCHDOWN: (
            "airframe.on_ground",
            "ground.speed_mps",
            "navigation.heading_deg",
        ),
        MissionPhaseState.ROLLOUT: ("ground.speed_mps", "navigation.heading_deg"),
        MissionPhaseState.STOP: ("ground.speed_mps", "controls.parking_brake_ratio"),
        MissionPhaseState.AFTER_LANDING: (
            "wing.flap_ratio",
            "lighting.strobe",
            "controls.elevator_trim_ratio",
        ),
        MissionPhaseState.SHUTDOWN: ("engine.running", "engine.rpm"),
    }

    def evaluate(
        self, snapshot: AircraftStateSnapshot, guidance: MissionGuidance
    ) -> CognitiveMissionTrace:
        with behavior.span(
            "cognition", "mission.phase_evidence", source="mission_snapshot",
            rule_id=guidance.source_rule_id, observed_sample_sequence=snapshot.sequence,
        ):
            trace = self._evaluate(snapshot, guidance)
            behavior.annotation(
                evidence=trace.perceptual_evidence, trace_id=trace.trace_id,
                attended_signals=trace.attended_signals, memory_retrievals=trace.memory_retrievals,
                workload=trace.workload, status_detail="snapshot_evidence",
            )
            return trace

    def _evaluate(
        self, snapshot: AircraftStateSnapshot, guidance: MissionGuidance
    ) -> CognitiveMissionTrace:
        attended = self.PHASE_ATTENTION.get(
            guidance.phase,
            ("automation.autopilot_engaged", "controls.parking_brake_ratio"),
        )
        evidence: dict[str, float | bool] = {}
        for signal in attended:
            value = (
                effective_airspeed_kt(snapshot)
                if signal == "airspeed.effective_kt"
                else snapshot.signals.get(signal)
            )
            if isinstance(value, bool):
                evidence[signal] = value
            elif isinstance(value, int | float):
                evidence[signal] = float(value)
            else:
                raise ValueError(f"Cognitive evidence is unavailable: {signal}")
        workload = min(1.0, 0.25 + len(attended) * 0.12)
        if guidance.phase in {
            MissionPhaseState.TAKEOFF_ROLL,
            MissionPhaseState.ROTATE,
            MissionPhaseState.APPROACH,
            MissionPhaseState.FLARE,
            MissionPhaseState.GO_AROUND,
        }:
            workload = min(1.0, workload + 0.2)
        return CognitiveMissionTrace(
            trace_id=str(uuid4()),
            snapshot_sequence=snapshot.sequence,
            phase=guidance.phase,
            perceptual_evidence=evidence,
            attended_signals=attended,
            memory_retrievals=(
                f"sop.cykf08.{guidance.phase.value.lower()}",
                "aircraft.c172sp.normal_procedures",
            ),
            production_rule_id=guidance.source_rule_id,
            selection_reason=f"selected action for {guidance.phase.value} mission state",
            workload=workload,
            guidance=guidance,
        )


class MissionStep(FrozenModel):
    phase: MissionPhaseState
    guidance: MissionGuidance
    control: ControlOutput
    entry_actions: tuple[DiscreteFlightAction, ...] = ()
    phase_changed: bool = False
    abort_mode: AbortMode = AbortMode.NONE
    reasons: tuple[str, ...] = ()
    complete: bool = False


class FullMissionResult(FrozenModel):
    status: Literal["PASS", "COMPLETED_WITH_DEVIATIONS", "ABORTED", "GO_AROUND"]
    final_phase: MissionPhaseState
    completed_phases: tuple[MissionPhaseState, ...]
    control_writes: int
    discrete_writes: int
    authority_released: bool
    reasons: tuple[str, ...] = ()


def mission_pitch_reference(
    config: FullMissionConfig,
    guidance: MissionGuidance,
    snapshot: AircraftStateSnapshot,
    *,
    cruise_pitch_offset_deg: float = 0.0,
) -> float:
    """Resolve mission energy/altitude semantics into the pitch reference both controllers track."""

    desired_pitch = guidance.target_pitch_deg
    if guidance.phase in {
        MissionPhaseState.INITIAL_CLIMB,
        MissionPhaseState.CLIMB,
        MissionPhaseState.GO_AROUND,
    }:
        speed_error = guidance.target_airspeed_kt - effective_airspeed_kt(snapshot)
        desired_pitch -= speed_error * 0.15
        return max(
            config.targets.climb_pitch_min_deg,
            min(config.targets.climb_pitch_max_deg, desired_pitch),
        )
    if guidance.phase in {MissionPhaseState.LEVEL_OFF, MissionPhaseState.CRUISE}:
        if guidance.target_altitude_ft is None:
            raise ValueError("Level-flight guidance requires a target altitude")
        altitude_error = guidance.target_altitude_ft - _numeric(snapshot, "altitude.msl_ft")
        vertical_speed = _numeric(snapshot, "vertical_speed.fpm")
        desired_pitch += altitude_error * 0.01 - vertical_speed * 0.002
        if guidance.phase is MissionPhaseState.CRUISE:
            desired_pitch += cruise_pitch_offset_deg
        return max(-5.0, min(8.0, desired_pitch))
    return desired_pitch


class ClosedLoopMissionController:
    def __init__(self, config: FullMissionConfig) -> None:
        self.config = config
        self.pitch = RateLimitedPid(config.pitch_controller)
        self.roll = RateLimitedPid(config.roll_controller)
        self.yaw = RateLimitedPid(config.yaw_controller)
        self.throttle = RateLimitedPid(config.throttle_controller, previous_output=0.0)
        self._phase: MissionPhaseState | None = None

    def reset(self) -> None:
        self.pitch.reset()
        self.roll.reset()
        self.yaw.reset()
        self.throttle.reset()
        self._phase = None

    def compute(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        *,
        pitch_reference_deg: float | None = None,
        roll_reference_deg: float | None = None,
    ) -> ControlOutput:
        if guidance.phase is not self._phase:
            self._phase = guidance.phase
            self.pitch.reset(self.pitch.previous_output)
            self.roll.reset(self.roll.previous_output)
            self.yaw.reset(self.yaw.previous_output)
            self.throttle.reset(self.throttle.previous_output)
        actual_airspeed = effective_airspeed_kt(snapshot)
        speed_error = guidance.target_airspeed_kt - actual_airspeed
        resolved_pitch_reference = (
            mission_pitch_reference(self.config, guidance, snapshot)
            if pitch_reference_deg is None
            else float(pitch_reference_deg)
        )
        if not math.isfinite(resolved_pitch_reference):
            raise ValueError("Mission pitch reference must be finite")
        pitch_error = resolved_pitch_reference - _numeric(snapshot, "attitude.pitch_deg")
        resolved_roll_reference = (
            guidance.target_roll_deg if roll_reference_deg is None else roll_reference_deg
        )
        if not math.isfinite(resolved_roll_reference):
            raise ValueError("Mission roll reference must be finite")
        roll_error = resolved_roll_reference - _numeric(snapshot, "attitude.roll_deg")
        heading_error = wrapped_heading_error(
            guidance.target_heading_deg, _numeric(snapshot, "navigation.heading_deg")
        )
        pitch = self.pitch.update(pitch_error, dt_s)
        roll = self.roll.update(
            roll_error + (heading_error * 0.15 if roll_reference_deg is None else 0.0), dt_s
        )
        # XPC CTRL yaw is positive for right rudder.  A C172 needs prompt right
        # rudder as full power is applied; waiting for heading error alone lets
        # the low-speed left-turning tendency build faster than this PID's
        # configured rate limiter can recover.  The feed-forward term is
        # confined to the ground/rotation phases and decays with airspeed, while
        # the PID remains responsible for closing the measured heading error.
        yaw = self.yaw.update(heading_error, dt_s)
        if guidance.phase is MissionPhaseState.TAKEOFF_ROLL:
            rotation_fraction = min(
                1.0,
                max(0.0, actual_airspeed / self.config.targets.rotation_speed_kt),
            )
            low_speed_bias = self.config.targets.takeoff_right_rudder_bias
            rotate_bias = self.config.targets.rotate_right_rudder_bias
            yaw += low_speed_bias + (rotate_bias - low_speed_bias) * rotation_fraction
        elif guidance.phase is MissionPhaseState.ROTATE:
            yaw += self.config.targets.rotate_right_rudder_bias
        yaw = max(self.config.yaw_controller.minimum, min(self.config.yaw_controller.maximum, yaw))
        throttle_correction = self.throttle.update(speed_error, dt_s)
        throttle = max(0.0, min(1.0, guidance.target_throttle + throttle_correction))
        if guidance.phase in {
            MissionPhaseState.TAKEOFF_ROLL,
            MissionPhaseState.ROTATE,
            MissionPhaseState.INITIAL_CLIMB,
            MissionPhaseState.CLIMB,
            MissionPhaseState.GO_AROUND,
        }:
            throttle = 1.0
        if guidance.phase in {
            MissionPhaseState.FLARE,
            MissionPhaseState.TOUCHDOWN,
            MissionPhaseState.ROLLOUT,
            MissionPhaseState.STOP,
            MissionPhaseState.SHUTDOWN,
            MissionPhaseState.COMPLETE,
            MissionPhaseState.ABORTED,
        }:
            throttle = 0.0
        return ControlOutput(
            control_model_id="cykf08_closed_loop_v1",
            pitch=pitch,
            roll=roll,
            yaw=yaw,
            throttle=throttle,
            metadata={
                "phase": guidance.phase.value,
                "source_rule_id": guidance.source_rule_id,
                "waypoint_id": guidance.route_waypoint_id,
                "controller_version": self.config.version,
                "pitch_reference_deg": resolved_pitch_reference,
            },
        )


class MissionControlModel(Protocol):
    """Small seam between mission semantics and continuous control."""

    def reset(self) -> None: ...

    def compute(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
    ) -> ControlOutput: ...


class FullMissionStateMachine:
    def __init__(
        self,
        config: FullMissionConfig,
        *,
        approach_deviations_are_advisory: bool = False,
        passed_waypoint_capture: bool = False,
    ) -> None:
        self.config = config
        self.phase = MissionPhaseState.COLD_DARK
        self.completed: list[MissionPhaseState] = []
        self.phase_elapsed_s = 0.0
        self.stable_elapsed_s = 0.0
        self.route_index = 0
        self._entry_pending = True
        self._go_around_count = 0
        self._approach_advisory_reported = False
        self._low_path_recovery_active = False
        self.approach_deviations_are_advisory = approach_deviations_are_advisory
        self.passed_waypoint_capture = passed_waypoint_capture

    def reset(self) -> None:
        self.phase = MissionPhaseState.COLD_DARK
        self.completed.clear()
        self.phase_elapsed_s = 0.0
        self.stable_elapsed_s = 0.0
        self.route_index = 0
        self._entry_pending = True
        self._go_around_count = 0
        self._approach_advisory_reported = False
        self._low_path_recovery_active = False

    def start_at(self, phase: MissionPhaseState, *, route_index: int = 0) -> None:
        if phase in {MissionPhaseState.COMPLETE, MissionPhaseState.ABORTED}:
            raise ValueError("A mission cannot start in a terminal phase")
        if not 0 <= route_index < len(self.config.route.waypoints):
            raise ValueError("Initial route index is outside the configured route")
        self.reset()
        self.phase = phase
        self.route_index = route_index

    @property
    def go_around_count(self) -> int:
        return self._go_around_count

    def step(
        self,
        snapshot: AircraftStateSnapshot,
        controller: MissionControlModel,
        dt_s: float,
        *,
        phase_actions_verified: bool = True,
    ) -> MissionStep:
        if dt_s <= 0.0 or not math.isfinite(dt_s):
            raise ValueError("Mission timestep must be finite and advancing")
        self._verify_required_state(snapshot)
        previous_phase = self.phase
        self.phase_elapsed_s += dt_s
        reasons = self._transition(snapshot, dt_s, phase_actions_verified)
        phase_changed = self.phase is not previous_phase
        if phase_changed:
            self.completed.append(previous_phase)
            self.phase_elapsed_s = 0.0
            self.stable_elapsed_s = 0.0
            self._entry_pending = True
        if self.phase_elapsed_s > self.config.maximum_phase_duration_s:
            self.phase = MissionPhaseState.ABORTED
            reasons = (*reasons, "mission phase watchdog expired")
            phase_changed = True
        guidance = self._guidance(snapshot)
        control = controller.compute(guidance, snapshot, dt_s)
        entry_actions = self.config.actions_for(self.phase) if self._entry_pending else ()
        self._entry_pending = False
        abort_mode = self._abort_mode(snapshot, reasons)
        return MissionStep(
            phase=self.phase,
            guidance=guidance,
            control=control,
            entry_actions=entry_actions,
            phase_changed=phase_changed,
            abort_mode=abort_mode,
            reasons=reasons,
            complete=self.phase is MissionPhaseState.COMPLETE,
        )

    def _verify_required_state(self, snapshot: AircraftStateSnapshot) -> None:
        for signal in (
            "attitude.pitch_deg",
            "attitude.roll_deg",
            "navigation.heading_deg",
            "airspeed.indicated_kt",
            "altitude.msl_ft",
            "altitude.agl_ft",
            "vertical_speed.fpm",
            "ground.speed_mps",
            "position.latitude_deg",
            "position.longitude_deg",
            "controls.parking_brake_ratio",
        ):
            _numeric(snapshot, signal)
        for signal in ("engine.running", "airframe.on_ground", "automation.autopilot_engaged"):
            _boolean(snapshot, signal)
        if snapshot.stale_signals:
            raise ValueError("Mission state contains stale signals")
        if _boolean(snapshot, "automation.autopilot_engaged"):
            raise ValueError("Autopilot must remain disengaged during the mission")

    def _transition(
        self,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        phase_actions_verified: bool,
    ) -> tuple[str, ...]:
        targets = self.config.targets
        airspeed = effective_airspeed_kt(snapshot)
        altitude = _numeric(snapshot, "altitude.msl_ft")
        agl = _numeric(snapshot, "altitude.agl_ft")
        vertical_speed = _numeric(snapshot, "vertical_speed.fpm")
        ground_speed = _numeric(snapshot, "ground.speed_mps")
        on_ground = _boolean(snapshot, "airframe.on_ground")
        engine_running = _boolean(snapshot, "engine.running")
        brake = _numeric(snapshot, "controls.parking_brake_ratio")
        envelope_reasons = self._operational_envelope_reasons(snapshot)
        if envelope_reasons and self.phase is not MissionPhaseState.APPROACH:
            self.phase = MissionPhaseState.ABORTED
            return envelope_reasons
        reasons: tuple[str, ...] = ()
        if self.phase is MissionPhaseState.COLD_DARK:
            if engine_running or not on_ground or brake < 0.95:
                return ("cold-dark runway baseline is not verified",)
            if phase_actions_verified:
                self.phase = MissionPhaseState.PREFLIGHT
        elif self.phase is MissionPhaseState.PREFLIGHT:
            if phase_actions_verified and not engine_running and on_ground and brake >= 0.95:
                self.phase = MissionPhaseState.ENGINE_START
        elif self.phase is MissionPhaseState.ENGINE_START:
            oil_pressure = _numeric(snapshot, "engine.oil_pressure_psi")
            rpm = _numeric(snapshot, "engine.rpm")
            if engine_running and oil_pressure >= 20.0 and rpm >= 500.0:
                self.phase = MissionPhaseState.BEFORE_TAKEOFF
        elif self.phase is MissionPhaseState.BEFORE_TAKEOFF:
            if phase_actions_verified and engine_running and brake >= 0.95:
                self.phase = MissionPhaseState.TAKEOFF_ROLL
        elif self.phase is MissionPhaseState.TAKEOFF_ROLL:
            if not engine_running:
                self.phase = MissionPhaseState.ABORTED
                reasons = ("engine stopped during takeoff roll",)
            elif airspeed >= targets.rotation_speed_kt:
                self.phase = MissionPhaseState.ROTATE
        elif self.phase is MissionPhaseState.ROTATE:
            if not on_ground and agl >= 20.0:
                self.phase = MissionPhaseState.INITIAL_CLIMB
        elif self.phase is MissionPhaseState.INITIAL_CLIMB:
            if agl >= targets.initial_climb_agl_ft:
                self.phase = MissionPhaseState.CLIMB
        elif self.phase is MissionPhaseState.CLIMB:
            if altitude >= targets.target_altitude_ft - targets.level_tolerance_ft:
                self.phase = MissionPhaseState.LEVEL_OFF
        elif self.phase is MissionPhaseState.LEVEL_OFF:
            stable = (
                abs(altitude - targets.target_altitude_ft) <= targets.level_tolerance_ft
                and abs(vertical_speed) <= targets.level_vertical_speed_fpm
            )
            self.stable_elapsed_s = self.stable_elapsed_s + dt_s if stable else 0.0
            if self.stable_elapsed_s >= 5.0:
                self.phase = MissionPhaseState.CRUISE
        elif self.phase is MissionPhaseState.CRUISE:
            stable = (
                abs(altitude - targets.target_altitude_ft) <= targets.level_tolerance_ft
                and abs(vertical_speed) <= targets.level_vertical_speed_fpm
            )
            self.stable_elapsed_s = self.stable_elapsed_s + dt_s if stable else 0.0
            if self.stable_elapsed_s >= targets.cruise_duration_s:
                self.phase = MissionPhaseState.RETURN
        elif self.phase in {MissionPhaseState.RETURN, MissionPhaseState.DESCENT}:
            self._advance_route(snapshot)
            if self.route_index >= 2:
                self.phase = MissionPhaseState.DESCENT
            if self.route_index >= len(self.config.route.waypoints) - 1:
                self.phase = MissionPhaseState.APPROACH
        elif self.phase is MissionPhaseState.APPROACH:
            along, cross = self._runway_position(snapshot)
            unstable_reasons: list[str] = []
            if abs(cross) > targets.maximum_approach_cross_track_m:
                unstable_reasons.append(f"cross-track {cross:.1f} m")
            if vertical_speed < -targets.maximum_approach_sink_fpm:
                unstable_reasons.append(f"sink rate {vertical_speed:.1f} fpm")
            if abs(airspeed - targets.approach_speed_kt) > 10.0:
                unstable_reasons.append(f"effective airspeed {airspeed:.1f} kt")
            instability_active = bool(unstable_reasons) and agl <= 500.0
            self.stable_elapsed_s = self.stable_elapsed_s + dt_s if instability_active else 0.0
            if on_ground:
                if self.approach_deviations_are_advisory:
                    self.phase = MissionPhaseState.TOUCHDOWN
                    reasons = (
                        "advisory unexpected approach ground contact: "
                        f"runway along {along:.1f} m, cross-track {cross:.1f} m",
                    )
                else:
                    self.phase = MissionPhaseState.ABORTED
                    reasons = ("unexpected ground contact before the flare/touchdown gate",)
            elif (
                instability_active and self.stable_elapsed_s >= targets.approach_instability_hold_s
            ):
                details = ", ".join(unstable_reasons)
                if self.approach_deviations_are_advisory:
                    # Discovery runs deliberately preserve the remainder of the
                    # mission chain so later flare, touchdown, rollout and
                    # shutdown defects can be observed in one simulator setup.
                    # Strict G13/G14 operation retains the go-around below.
                    if not self._approach_advisory_reported:
                        reasons = (f"advisory unstable approach: {details}",)
                        self._approach_advisory_reported = True
                    self.stable_elapsed_s = 0.0
                else:
                    self.phase = MissionPhaseState.GO_AROUND
                    self._go_around_count += 1
                    reasons = (f"unstable approach triggered go-around: {details}",)
            elif agl <= targets.flare_agl_ft and -200.0 <= along <= 1000.0:
                self.phase = MissionPhaseState.FLARE
        elif self.phase is MissionPhaseState.FLARE:
            if on_ground:
                self.phase = MissionPhaseState.TOUCHDOWN
        elif self.phase is MissionPhaseState.TOUCHDOWN:
            if on_ground and ground_speed <= targets.rollout_speed_mps:
                self.phase = MissionPhaseState.ROLLOUT
        elif self.phase is MissionPhaseState.ROLLOUT:
            if on_ground and ground_speed <= targets.stop_speed_mps:
                self.phase = MissionPhaseState.STOP
        elif self.phase is MissionPhaseState.STOP:
            if phase_actions_verified and on_ground and ground_speed <= targets.stop_speed_mps:
                self.phase = MissionPhaseState.AFTER_LANDING
        elif self.phase is MissionPhaseState.AFTER_LANDING:
            if phase_actions_verified and on_ground and ground_speed <= targets.stop_speed_mps:
                self.phase = MissionPhaseState.SHUTDOWN
        elif self.phase is MissionPhaseState.SHUTDOWN:
            if not engine_running and brake >= 0.95:
                self.phase = MissionPhaseState.COMPLETE
        elif self.phase is MissionPhaseState.GO_AROUND:
            if self._go_around_count > 1:
                self.phase = MissionPhaseState.ABORTED
                reasons = ("second unstable approach is not permitted",)
            elif agl >= targets.initial_climb_agl_ft and vertical_speed > 0.0:
                self.route_index = 0
                self.phase = MissionPhaseState.RETURN
        return reasons

    def _operational_envelope_reasons(self, snapshot: AircraftStateSnapshot) -> tuple[str, ...]:
        targets = self.config.targets
        phase = self.phase
        on_ground = _boolean(snapshot, "airframe.on_ground")
        airspeed = effective_airspeed_kt(snapshot)
        pitch = _numeric(snapshot, "attitude.pitch_deg")
        roll = _numeric(snapshot, "attitude.roll_deg")
        vertical_speed = _numeric(snapshot, "vertical_speed.fpm")
        engine_running = _boolean(snapshot, "engine.running")
        reasons: list[str] = []
        if not on_ground:
            if not engine_running:
                reasons.append("engine stopped while airborne")
            if airspeed < targets.minimum_airborne_airspeed_kt:
                reasons.append("airborne airspeed fell below the mission envelope")
            if airspeed > targets.maximum_normal_airspeed_kt:
                reasons.append("airspeed exceeded the normal mission envelope")
            if abs(roll) > targets.maximum_bank_deg:
                reasons.append("bank angle exceeded the mission envelope")
            if not -10.0 <= pitch <= 20.0:
                reasons.append("pitch angle exceeded the mission envelope")
            if vertical_speed < -targets.maximum_airborne_sink_fpm:
                reasons.append("sink rate exceeded the airborne mission envelope")
        runway_phases = {
            MissionPhaseState.TAKEOFF_ROLL,
            MissionPhaseState.ROTATE,
            MissionPhaseState.TOUCHDOWN,
            MissionPhaseState.ROLLOUT,
        }
        if phase in runway_phases:
            _, cross = self._runway_position(snapshot)
            heading_error = wrapped_heading_error(
                targets.runway_heading_deg,
                _numeric(snapshot, "navigation.heading_deg"),
            )
            if abs(cross) > targets.maximum_takeoff_cross_track_m:
                reasons.append("runway cross-track limit exceeded")
            if abs(heading_error) > targets.maximum_runway_heading_error_deg:
                reasons.append("runway heading limit exceeded")
        return tuple(reasons)

    def _advance_route(self, snapshot: AircraftStateSnapshot) -> None:
        route = self.config.route
        if self.route_index >= len(route.waypoints):
            return
        waypoint = route.waypoints[self.route_index]
        distance = self._distance_to(snapshot, waypoint)
        capture = (
            self.config.route_geometry.final_capture_radius_m
            if waypoint.waypoint_id == "runway.threshold"
            else self.config.route_geometry.waypoint_capture_radius_m
        )
        passed = False
        if self.passed_waypoint_capture and waypoint.waypoint_id != "runway.threshold":
            if self.route_index:
                previous = route.waypoints[self.route_index - 1]
                start_n, start_e = self.config.runway.to_runway_frame(
                    previous.latitude_deg, previous.longitude_deg
                )
            else:
                start_n, start_e = 0.0, 0.0
            end_n, end_e = self.config.runway.to_runway_frame(
                waypoint.latitude_deg, waypoint.longitude_deg
            )
            now_n, now_e = self._runway_position(snapshot)
            dn, de = end_n - start_n, end_e - start_e
            length = math.hypot(dn, de)
            if length >= 1:
                along = ((now_n - start_n) * dn + (now_e - start_e) * de) / length
                cross = ((now_e - start_e) * dn - (now_n - start_n) * de) / length
                # Only a narrow, bounded overshoot corridor may capture a missed fix.
                passed = length <= along <= length + 2 * capture and abs(cross) <= capture
        if distance <= capture or passed:
            self.route_index += 1

    def _distance_to(self, snapshot: AircraftStateSnapshot, waypoint: MissionWaypoint) -> float:
        latitude = _numeric(snapshot, "position.latitude_deg")
        longitude = _numeric(snapshot, "position.longitude_deg")
        along_now, cross_now = self.config.runway.to_runway_frame(latitude, longitude)
        along_target, cross_target = self.config.runway.to_runway_frame(
            waypoint.latitude_deg, waypoint.longitude_deg
        )
        return math.hypot(along_target - along_now, cross_target - cross_now)

    def _runway_position(self, snapshot: AircraftStateSnapshot) -> tuple[float, float]:
        return self.config.runway.to_runway_frame(
            _numeric(snapshot, "position.latitude_deg"),
            _numeric(snapshot, "position.longitude_deg"),
        )

    def _guidance(self, snapshot: AircraftStateSnapshot) -> MissionGuidance:
        targets = self.config.targets
        phase = self.phase
        heading = targets.runway_heading_deg
        airspeed = targets.climb_speed_kt
        altitude: float | None = targets.target_altitude_ft
        pitch = 0.0
        roll = 0.0
        throttle = 0.0
        waypoint_id: str | None = None
        if phase in {MissionPhaseState.TAKEOFF_ROLL, MissionPhaseState.ROTATE}:
            airspeed = targets.rotation_speed_kt
            pitch = targets.rotation_pitch_deg if phase is MissionPhaseState.ROTATE else 0.0
            throttle = 1.0
        elif phase in {
            MissionPhaseState.INITIAL_CLIMB,
            MissionPhaseState.CLIMB,
            MissionPhaseState.GO_AROUND,
        }:
            pitch = (targets.climb_pitch_min_deg + targets.climb_pitch_max_deg) / 2.0
            throttle = 1.0
        elif phase in {MissionPhaseState.LEVEL_OFF, MissionPhaseState.CRUISE}:
            airspeed = targets.cruise_speed_kt
            pitch = 2.0
            throttle = 0.55
        elif phase in {MissionPhaseState.RETURN, MissionPhaseState.DESCENT}:
            route = self.config.route
            index = min(self.route_index, len(route.waypoints) - 1)
            waypoint = route.waypoints[index]
            heading = self.config.runway.bearing_to(
                _numeric(snapshot, "position.latitude_deg"),
                _numeric(snapshot, "position.longitude_deg"),
                waypoint.latitude_deg,
                waypoint.longitude_deg,
            )
            airspeed = waypoint.target_airspeed_kt
            altitude = waypoint.altitude_ft
            altitude_error = waypoint.altitude_ft - _numeric(snapshot, "altitude.msl_ft")
            vertical_speed = _numeric(snapshot, "vertical_speed.fpm")
            pitch = max(
                -5.0,
                min(5.0, altitude_error / 100.0 - vertical_speed * 0.003),
            )
            if altitude_error > 100.0:
                throttle = 0.55
            else:
                throttle = 0.45 if altitude_error >= -100.0 else 0.3
            waypoint_id = waypoint.waypoint_id
        elif phase is MissionPhaseState.APPROACH:
            airspeed = targets.approach_speed_kt
            along, cross = self._runway_position(snapshot)
            # Pure pursuit only asked for about one degree of correction from
            # the 6 km final fix and repeatedly arrived outside the runway
            # corridor.  Use an explicit centreline intercept angle which
            # decays continuously as cross-track error closes.
            intercept_deg = max(-12.0, min(12.0, cross * 0.05))
            heading = (self.config.runway.magnetic_heading_deg + intercept_deg) % 360.0
            final_agl_ft = targets.final_intercept_altitude_ft - self.config.runway.elevation_ft
            agl = _numeric(snapshot, "altitude.agl_ft")
            vertical_speed = _numeric(snapshot, "vertical_speed.fpm")
            glide_agl_ft = max(
                targets.flare_agl_ft,
                min(
                    final_agl_ft,
                    max(0.0, targets.touchdown_target_along_m - along)
                    * final_agl_ft
                    / self.config.route_geometry.final_intercept_m,
                ),
            )
            altitude = self.config.runway.elevation_ft + glide_agl_ft
            glide_error_ft = glide_agl_ft - agl
            pitch = max(
                -5.0,
                min(6.0, -1.5 + glide_error_ft * 0.02 - vertical_speed * 0.0025),
            )
            effective_speed = effective_airspeed_kt(snapshot)
            in_flare_corridor = -200.0 <= along <= 1000.0
            throttle = 0.30 if agl <= 50.0 and in_flare_corridor else 0.45
            # A low-but-energetic aircraft must recapture the geometric path
            # before continuing descent.  The first landing-debug run held
            # speed but remained roughly 140 ft below path and contacted
            # terrain 1.6 km before the threshold.  Couple a positive pitch
            # floor with power so recapture does not trade away airspeed.
            if self._low_path_recovery_active:
                if glide_error_ft < 25.0 or agl >= 350.0:
                    self._low_path_recovery_active = False
            elif glide_error_ft > 60.0 and agl < 350.0:
                self._low_path_recovery_active = True
            if self._low_path_recovery_active:
                pitch = max(pitch, min(6.0, 4.0 + glide_error_ft * 0.01))
                throttle = max(throttle, 0.65)
            # Protect energy before trying to climb back to the geometric
            # glide path.  The first live final showed that combining full
            # flap drag with a pitch-up altitude correction could decay below
            # 53 kt and touch down several kilometres short.
            if effective_speed < 60.0:
                pitch = min(pitch, 0.0)
                throttle = max(throttle, 0.70)
            if effective_speed < 55.0:
                pitch = min(pitch, -1.0)
                throttle = max(throttle, 0.90)
        elif phase is MissionPhaseState.FLARE:
            airspeed = targets.approach_speed_kt
            altitude = None
            pitch = 6.0
            throttle = 0.0
        elif phase in {MissionPhaseState.TOUCHDOWN, MissionPhaseState.ROLLOUT}:
            airspeed = 0.0
            altitude = None
            pitch = 0.0
            throttle = 0.0
            _, cross = self._runway_position(snapshot)
            rollout_intercept_deg = max(-5.0, min(5.0, cross * 0.10))
            heading = (self.config.runway.magnetic_heading_deg + rollout_intercept_deg) % 360.0
        elif phase in {
            MissionPhaseState.COLD_DARK,
            MissionPhaseState.PREFLIGHT,
            MissionPhaseState.ENGINE_START,
            MissionPhaseState.BEFORE_TAKEOFF,
            MissionPhaseState.STOP,
            MissionPhaseState.AFTER_LANDING,
            MissionPhaseState.SHUTDOWN,
            MissionPhaseState.COMPLETE,
            MissionPhaseState.ABORTED,
        }:
            airspeed = 0.0
            altitude = None
            pitch = 0.0
            throttle = 0.0
        return MissionGuidance(
            phase=phase,
            target_heading_deg=heading,
            target_airspeed_kt=airspeed,
            target_altitude_ft=altitude,
            target_pitch_deg=pitch,
            target_roll_deg=roll,
            target_throttle=throttle,
            route_waypoint_id=waypoint_id,
            source_rule_id=f"mission.cykf08.{phase.value.lower()}",
        )

    def _abort_mode(self, snapshot: AircraftStateSnapshot, reasons: tuple[str, ...]) -> AbortMode:
        if self.phase is MissionPhaseState.GO_AROUND:
            return AbortMode.GO_AROUND
        if (
            self.approach_deviations_are_advisory
            and reasons
            and all(reason.startswith("advisory ") for reason in reasons)
        ):
            return AbortMode.NONE
        if self.phase is not MissionPhaseState.ABORTED and not reasons:
            return AbortMode.NONE
        if _boolean(snapshot, "airframe.on_ground"):
            if effective_airspeed_kt(snapshot) < self.config.targets.rotation_speed_kt:
                return AbortMode.REJECT_TAKEOFF
            return AbortMode.HOLD_BRAKES
        return AbortMode.NEUTRALIZE_AND_RELEASE
