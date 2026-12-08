"""Intermittent hand-throttle movements and sustained-force elevator trim intent."""

from __future__ import annotations

import math
from typing import Any, Literal, get_args

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from digital_pilot import behavior
from digital_pilot.control.lateral_guidance import clip
from digital_pilot.control.lateral_state import number, on_ground
from digital_pilot.control.perceptual_gate import SPMContract, finite_number
from digital_pilot.types import AircraftStateSnapshot

ThrottleRegime = Literal[
    "TAKEOFF_FULL_POWER",
    "GO_AROUND_FULL_POWER",
    "FLARE_IDLE",
    "GROUND_IDLE",
    "CRUISE",
    "DESCENT",
    "APPROACH",
    "ENERGY_RECOVERY",
    "STEPPED_ENERGY",
]

IAS_KINETIC_HEAD_FT_PER_KT_SQUARED = 0.514444**2 / (2 * 9.80665 * 0.3048)


class PulsedEnergyInceptorConfig(SPMContract):
    refractory_s: float = Field(default=2.0, gt=0)
    energy_trigger_ft: float = Field(default=10.0, gt=0)
    airspeed_trigger_kt: float = Field(default=2.0, gt=0)
    energy_gain_per_ft: float = Field(default=0.001, ge=0)
    airspeed_gain_per_kt: float = Field(default=0.005, ge=0)
    minimum_quantum: float = Field(default=0.02, gt=0, le=1)
    maximum_step: float = Field(default=0.10, gt=0, le=1)
    approach_fine_step_size: float | None = Field(default=None, gt=0, le=0.25)
    approach_fine_band_kt: float = Field(default=4.5, ge=0)
    minimum_throttle: float = Field(default=0, ge=0, lt=1)
    maximum_throttle: float = Field(default=1, gt=0, le=1)
    underspeed_reduce_guard_kt: float = Field(default=3.0, ge=0.0)
    approach_minimum_throttle: float = Field(default=0.20, ge=0.0, lt=1.0)
    lever_slewing_rate_per_s: float = Field(default=0.80, gt=0)
    minimum_trim_agl_ft: float = Field(default=300, ge=0)
    trim_threshold_n: float = Field(default=1.0, gt=0)
    trim_hold_s: float = Field(default=2.0, gt=0)
    trim_step_ratio: float = Field(default=0.02, gt=0, le=1)
    trim_relief_deg_per_ratio: float = Field(default=10.0, gt=0)
    airspeed_response_kt_per_ratio: float = Field(default=20.0, ge=0)
    airspeed_response_tau_s: float = Field(default=3.0, gt=0)

    @model_serializer(mode="wrap")
    def serialize_optional_fine_step(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        # Archived simulator sessions fingerprint the serialized nested controller config.
        fields: dict[str, Any] = handler(self)
        if self.approach_fine_step_size is None and self.approach_fine_band_kt == 4.5:
            fields.pop("approach_fine_step_size", None)
            fields.pop("approach_fine_band_kt", None)
        return fields

    @model_validator(mode="after")
    def feasible_steps(self) -> PulsedEnergyInceptorConfig:
        if (
            self.maximum_throttle <= self.minimum_throttle
            or self.minimum_quantum > self.maximum_step
            or self.approach_minimum_throttle > self.maximum_throttle
        ):
            raise ValueError("Invalid closed-loop throttle bounds or step quantum")
        return self


class EnergyInceptorResult(SPMContract):
    regime: ThrottleRegime
    total_energy_error_ft: float
    distribution_error_ft: float
    perceived_total_energy_error_ft: float
    perceived_airspeed_error_kt: float
    held_throttle: float = Field(ge=0, le=1)
    throttle: float = Field(ge=0, le=1)
    throttle_step_delta: float = Field(ge=-1, le=1)
    since_throttle_step_s: float = Field(ge=0)
    filtered_pitch_force_n: float
    recommended_trim_delta_ratio: float = Field(ge=-1, le=1)
    trim_relief_deg: float


class PulsedThrottleTrimController:
    def __init__(self, config: PulsedEnergyInceptorConfig) -> None:
        self.config = config
        self.reset()

    def reset(self) -> None:
        self._throttle: float | None = None
        self._procedural = False
        self._has_pulsed = False
        self._held = self._since_step = self._initial_lever = 0.0
        self.predicted_airspeed_change_kt = 0.0
        self._force = self._trim_ratio = self._trim_dwell = 0.0
        self._trim_direction = 0

    @property
    def trim_relief_deg(self) -> float:
        return self._trim_ratio * self.config.trim_relief_deg_per_ratio

    def _move_target(
        self,
        regime: ThrottleRegime,
        energy: float,
        speed_error: float,
        dt_s: float,
        start_energy_recovery: bool,
        *,
        approach_active: bool,
        measured_speed_error_kt: float,
    ) -> float:
        cfg = self.config
        if regime in ("TAKEOFF_FULL_POWER", "GO_AROUND_FULL_POWER", "FLARE_IDLE", "GROUND_IDLE"):
            self._procedural = True
            self._held = float(regime in ("TAKEOFF_FULL_POWER", "GO_AROUND_FULL_POWER"))
            self._since_step = 0.0
            return 0.0
        assert self._throttle is not None
        if self._procedural:
            self._held = self._throttle
            self._procedural = False
        approach_power = regime in ("APPROACH", "ENERGY_RECOVERY") or (
            regime == "STEPPED_ENERGY" and approach_active
        )
        minimum = (
            max(cfg.minimum_throttle, cfg.approach_minimum_throttle)
            if approach_power
            else cfg.minimum_throttle
        )
        underspeed = approach_power and (
            max(speed_error, measured_speed_error_kt) > cfg.underspeed_reduce_guard_kt
        )
        if underspeed:
            self._held = max(self._held, self._throttle)
        self._held = max(minimum, min(cfg.maximum_throttle, self._held))
        self._since_step += dt_s
        if start_energy_recovery and not self._has_pulsed:
            self._since_step = max(self._since_step, cfg.refractory_s)
        if self._since_step + 1e-12 < cfg.refractory_s or (
            abs(energy) < cfg.energy_trigger_ft and abs(speed_error) < cfg.airspeed_trigger_kt
        ):
            return 0.0
        demand = clip(
            cfg.energy_gain_per_ft * energy + cfg.airspeed_gain_per_kt * speed_error,
            cfg.maximum_step,
        )
        quantum = cfg.minimum_quantum
        maximum_step = cfg.maximum_step
        if (
            regime == "APPROACH"
            and cfg.approach_fine_step_size is not None
            and abs(speed_error) <= cfg.approach_fine_band_kt
        ):
            quantum = maximum_step = min(cfg.approach_fine_step_size, cfg.minimum_quantum)
        if abs(demand) < quantum or (underspeed and demand < 0):
            return 0.0
        quanta = min(
            math.floor(abs(demand) / quantum + 0.5),
            math.floor(maximum_step / quantum + 1e-12),
        )
        delta = math.copysign(quanta * quantum, demand)
        target = max(minimum, min(cfg.maximum_throttle, self._held + delta))
        applied = target - self._held
        if applied:
            self._held = target
            self._since_step = 0.0
            self._has_pulsed = True
        return applied

    def _trim(self, force: float, dt_s: float, eligible: bool) -> float:
        cfg = self.config
        # Exact first-order response over the delivery interval, tau_f = 1 s.
        previous = self._force
        self._force += -math.expm1(-dt_s) * (force - self._force)
        direction = 1 if self._force > 0 else -1
        if not eligible or abs(self._force) <= cfg.trim_threshold_n:
            self._trim_dwell = 0.0
            self._trim_direction = 0
            return 0.0
        if direction != self._trim_direction:
            self._trim_dwell = 0.0
        self._trim_direction = direction
        dwell = dt_s
        if direction * previous < cfg.trim_threshold_n:
            # Solve the same filter response for the threshold crossing within this tick.
            threshold = direction * cfg.trim_threshold_n
            crossing_s = math.log1p((threshold - previous) / (force - threshold))
            dwell = max(0.0, dt_s - crossing_s)
        self._trim_dwell += dwell
        if self._trim_dwell + 1e-12 < cfg.trim_hold_s:
            return 0.0
        target = clip(self._trim_ratio + direction * cfg.trim_step_ratio, 1)
        applied = target - self._trim_ratio
        self._trim_ratio, self._trim_dwell = target, 0.0
        return applied

    def step(
        self,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        *,
        target_airspeed_kt: float,
        target_altitude_ft: float | None,
        pitch_force_n: float,
        regime: ThrottleRegime,
        perceived_airspeed_error_kt: float | None = None,
        start_energy_recovery: bool = False,
        approach_active: bool = False,
    ) -> EnergyInceptorResult:
        cfg = self.config
        if finite_number(dt_s, "dt_s") <= 0 or regime not in get_args(ThrottleRegime):
            raise ValueError("Invalid throttle regime or timestep")
        force = finite_number(pitch_force_n, "pitch_force_n")
        target = finite_number(target_airspeed_kt, "target_airspeed_kt")
        actual = number(snapshot, "airspeed.indicated_kt")
        if min(target, actual) < 0:
            raise ValueError("Energy calculation requires nonnegative airspeeds")
        dh = (
            0.0
            if target_altitude_ft is None
            else (
                finite_number(target_altitude_ft, "target_altitude_ft")
                - number(snapshot, "altitude.msl_ft")
            )
        )
        speed_error = (
            target - actual
            if perceived_airspeed_error_kt is None
            else (finite_number(perceived_airspeed_error_kt, "perceived_airspeed_error_kt"))
        )
        # Specific kinetic energy head in equivalent feet, with IAS in knots.
        coefficient = IAS_KINETIC_HEAD_FT_PER_KT_SQUARED
        kinetic = coefficient * (target - actual) * (target + actual)
        perceived_ias = max(0.0, target - speed_error)
        perceived_energy = dh + coefficient * (target - perceived_ias) * (target + perceived_ias)
        eligible = (
            not on_ground(snapshot)
            and number(snapshot, "altitude.agl_ft") >= cfg.minimum_trim_agl_ft
        )
        if self._throttle is None:
            lever = number(snapshot, "engine.throttle_ratio")
            if not 0 <= lever <= 1:
                raise ValueError("Initial throttle readback is outside 0..1")
            self._initial_lever = self._held = self._throttle = lever
        pulse = self._move_target(
            regime,
            perceived_energy,
            speed_error,
            dt_s,
            start_energy_recovery,
            approach_active=approach_active,
            measured_speed_error_kt=target - actual,
        )
        travel = cfg.lever_slewing_rate_per_s * dt_s
        distance = self._held - self._throttle
        if abs(distance) <= travel + 1e-15:
            self._throttle = self._held
        else:
            self._throttle += math.copysign(travel, distance)
        # Subjective speed response to the pilot's own lever travel during a blind window.
        expected_kt = cfg.airspeed_response_kt_per_ratio * (self._throttle - self._initial_lever)
        self.predicted_airspeed_change_kt += -math.expm1(-dt_s / cfg.airspeed_response_tau_s) * (
            expected_kt - self.predicted_airspeed_change_kt
        )
        trim = self._trim(force, dt_s, eligible)
        result = EnergyInceptorResult(
            regime=regime,
            total_energy_error_ft=dh + kinetic,
            distribution_error_ft=dh - kinetic,
            perceived_total_energy_error_ft=perceived_energy,
            perceived_airspeed_error_kt=speed_error,
            held_throttle=self._held,
            throttle=self._throttle,
            throttle_step_delta=pulse,
            since_throttle_step_s=self._since_step,
            filtered_pitch_force_n=self._force,
            recommended_trim_delta_ratio=trim,
            trim_relief_deg=self.trim_relief_deg,
        )
        for name, delta in (("throttle_step", pulse), ("trim_step", trim)):
            if delta:
                behavior.point(
                    "discrete",
                    name,
                    source="energy_inceptor",
                    sequence=snapshot.sequence,
                    **result.model_dump(),
                )
        return result
