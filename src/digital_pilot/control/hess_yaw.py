"""Direct force-mapped Hess pedal control in ground and airborne yaw regimes."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from digital_pilot.control.hess_config import HessParameters
from digital_pilot.control.hess_core import HessPilotCore, HessRuntimeModulation
from digital_pilot.control.lateral_guidance import clip
from digital_pilot.control.lateral_state import number, on_ground, wrapped_degrees
from digital_pilot.control.perceptual_gate import SPMContract, finite_number
from digital_pilot.types import AircraftStateSnapshot, FrozenModel


def hess_contract_input(value: object) -> object:
    """Validate numeric leaves before legacy contracts can coerce a bool to a gain or seed."""
    if isinstance(value, FrozenModel):
        return hess_contract_input(value.model_dump())
    if isinstance(value, dict):
        if "remnant_seed" in value:
            seed = value["remnant_seed"]
            if type(seed) is not int or seed < 0:
                raise ValueError("remnant_seed must be a nonnegative integer")
        return {k: hess_contract_input(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return tuple(hess_contract_input(v) for v in value)
    if isinstance(value, bool) or isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Hess mapping and parameter values must be finite and numeric")
    return value


class HessYawMapping(SPMContract):
    gain_ratio_per_n: float | None = Field(default=None, gt=0)
    sign: Literal[-1, 1] | None = None
    bias: float = Field(default=0, ge=-1, le=1)
    deadzone_n: float = Field(default=0, ge=0)
    sideslip_error_sign: Literal[-1, 1] = 1

    @field_validator("sign", "sideslip_error_sign", mode="before")
    @classmethod
    def integer_sign(cls, value: object) -> object:
        if value is not None and type(value) is not int:
            raise ValueError("A pedal sign must be an integer")
        return value

    @model_validator(mode="after")
    def complete_pair(self) -> HessYawMapping:
        if (self.sign is None) != (self.gain_ratio_per_n is None):
            raise ValueError("Specify pedal gain and sign together")
        return self

    @property
    def calibrated(self) -> bool:
        return self.gain_ratio_per_n is not None and self.sign is not None


class HessYawConfig(SPMContract):
    parameters: HessParameters
    mapping: HessYawMapping
    core_period_s: float = Field(default=0.02, gt=0, le=0.1)
    maximum_sample_gap_s: float = Field(default=0.30, gt=0, le=2)
    ground_transition_agl_ft: float = Field(default=25, ge=0, le=200)
    rotation_speed_kt: float = Field(default=55, gt=20, le=120)
    takeoff_low_speed_rudder_bias: float = Field(default=0.38, ge=-1, le=1)
    takeoff_rotate_rudder_bias: float = Field(default=0.12, ge=-1, le=1)
    ari_gain: float = Field(default=0.18, ge=-1, le=1)
    preview_authority: float = Field(default=1, ge=0, le=2)
    decrab_heading_weight: float = Field(default=0.65, ge=0, le=1)
    output_limit: float = Field(default=0.50, gt=0, le=1)
    output_rate_per_s: float = Field(default=0.60, gt=0, le=5)
    output_acceleration_per_s2: float = Field(default=2, gt=0, le=20)
    maximum_sideslip_deg: float = Field(default=15, gt=0, le=45)
    maximum_yaw_rate_deg_s: float = Field(default=45, gt=0, le=180)

    @field_validator("parameters", mode="before")
    @classmethod
    def strict_parameters(cls, value: object) -> HessParameters:
        return HessParameters.model_validate(hess_contract_input(value), strict=True)


class PerceivedHessAxis:
    """Each axis owns its delay lines, fixed-step clock and seeded remnant."""

    def __init__(self, parameters: HessParameters, period_s: float) -> None:
        # The gate already subtracts the error threshold, including in continuous mode.
        # Preserve the independent trend/rate threshold and the original hashed parameters.
        self.core = HessPilotCore(
            parameters.model_copy(update={"perceptual_error_deadband_deg": 0.0})
        )
        self.period_s = period_s
        self.remainder_s = 0.0

    def step(
        self, error: float, dt_s: float, modulation: HessRuntimeModulation | None = None
    ) -> tuple[float, dict[str, Any]]:
        elapsed = self.remainder_s + dt_s
        steps = math.floor(elapsed / self.period_s + 1e-12)
        for _ in range(steps):
            self.core.step_modulated(error, self.period_s, modulation)
        self.remainder_s = max(0.0, elapsed - steps * self.period_s)
        result = self.core.last_result
        force = result.total_pilot_output_n if result else 0.0
        return force, {"core_steps": steps, "state": result.model_dump() if result else None}


class BoundedInceptor:
    """One position, speed and acceleration limiter after summing all command terms."""

    def __init__(self, limit: float, speed: float, acceleration: float) -> None:
        self.limit, self.speed, self.acceleration = limit, speed, acceleration
        self.position = self.rate = 0.0

    def step(self, request: float, dt_s: float) -> float:
        bounded = clip(finite_number(request, "inceptor command"), self.limit)
        distance = bounded - self.position
        # Reserve braking distance even if the next delivery has a shorter timestep.
        # Solve |v| dt + v²/(2a) = remaining distance before advancing position.
        a = self.acceleration
        braking_speed = (
            2 * a * abs(distance) / (math.sqrt((a * dt_s) ** 2 + 2 * a * abs(distance)) + a * dt_s)
        )
        target_rate = math.copysign(min(self.speed, braking_speed), distance)
        self.rate += clip(target_rate - self.rate, a * dt_s)
        self.position = clip(self.position + self.rate * dt_s, self.limit)
        return self.position


def mapped_force(force: float, gain: float, sign: float, bias: float, deadzone: float) -> float:
    return bias + (sign * gain * force if abs(force) > deadzone else 0.0)


def check_sample(
    previous: AircraftStateSnapshot | None,
    snapshot: AircraftStateSnapshot,
    dt_s: float,
    maximum_gap_s: float,
) -> None:
    if not 0 < finite_number(dt_s, "dt_s") <= maximum_gap_s:
        raise ValueError("Sample gap exceeds the supported interval")
    now = snapshot.simulator_time_s
    if now is not None:
        finite_number(now, "simulator_time_s")
    if previous is None:
        return
    if (
        previous.aircraft_id != snapshot.aircraft_id
        or previous.aircraft_identity_token != snapshot.aircraft_identity_token
        or previous.sequence >= snapshot.sequence
    ):
        raise ValueError("Aircraft identity or sequence continuity lost")
    if previous.simulator_time_s is None and now is None:
        gap = (snapshot.timestamp - previous.timestamp).total_seconds()
    elif previous.simulator_time_s is not None and now is not None:
        gap = now - previous.simulator_time_s
    else:
        raise ValueError("Sample time source changed")
    if not 0 < gap <= maximum_gap_s + 1e-12:
        raise ValueError("Sample time continuity lost")


class HessYawControlModel:
    def __init__(self, config: HessYawConfig) -> None:
        if not config.mapping.calibrated:
            raise ValueError("Direct pedal control requires explicit gain and sign")
        self.config = config
        self.reset()

    def reset(self) -> None:
        cfg = self.config
        self._axis = PerceivedHessAxis(cfg.parameters, cfg.core_period_s)
        self._pedal = BoundedInceptor(
            cfg.output_limit, cfg.output_rate_per_s, cfg.output_acceleration_per_s2
        )
        self._previous: AircraftStateSnapshot | None = None

    @property
    def internal_model_output(self) -> float:
        return self._axis.core.last_internal_model_output

    def _ground_regime(self, snapshot: AircraftStateSnapshot) -> bool:
        return on_ground(snapshot) or (
            number(snapshot, "altitude.agl_ft") < self.config.ground_transition_agl_ft
        )

    def _check_envelope(self, snapshot: AircraftStateSnapshot) -> float:
        beta = number(snapshot, "aero.sideslip_deg")
        rate = number(snapshot, "rates.yaw_deg_s")
        if (not on_ground(snapshot) and abs(beta) > self.config.maximum_sideslip_deg) or abs(
            rate
        ) > self.config.maximum_yaw_rate_deg_s:
            raise ValueError("Yaw sideslip or rate envelope exceeded")
        return beta

    def raw_tracking_error(
        self,
        snapshot: AircraftStateSnapshot,
        *,
        target_heading_deg: float,
        decrab_active: bool = False,
    ) -> float:
        try:
            beta = self.config.mapping.sideslip_error_sign * self._check_envelope(snapshot)
            heading = finite_number(target_heading_deg, "target_heading_deg")
            if type(decrab_active) is not bool:
                raise ValueError("decrab_active must be boolean")
            ground = self._ground_regime(snapshot)
            if not ground and not decrab_active:
                return beta
            error = wrapped_degrees(heading, number(snapshot, "navigation.heading_deg"))
            w = 1.0 if ground else self.config.decrab_heading_weight
            return w * error + (1 - w) * beta
        except ValueError:
            self.reset()
            raise

    def step(
        self,
        perceived_error_deg: float,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        *,
        roll_command: float = 0.0,
        throttle_command: float = 0.0,
        decrab_active: bool = False,
        urgency: float = 0.0,
        crosswind_from_right_kt: float = 0.0,
        modulation: HessRuntimeModulation | None = None,
    ) -> tuple[float, dict[str, Any]]:
        cfg, mapping = self.config, self.config.mapping
        try:
            check_sample(self._previous, snapshot, dt_s, cfg.maximum_sample_gap_s)
            self._check_envelope(snapshot)
            finite_number(perceived_error_deg, "perceived yaw error")
            if (
                not -1 <= finite_number(roll_command, "roll_command") <= 1
                or not 0 <= finite_number(throttle_command, "throttle_command") <= 1
                or not 0 <= finite_number(urgency, "urgency") <= 1
                or abs(finite_number(crosswind_from_right_kt, "crosswind")) > 15
                or type(decrab_active) is not bool
            ):
                raise ValueError("Invalid yaw command or schedule")
            ground = self._ground_regime(snapshot)
            if ground:
                speed = number(snapshot, "airspeed.indicated_kt")
                fraction = max(0.0, min(1.0, speed / cfg.rotation_speed_kt))
                bias = cfg.takeoff_low_speed_rudder_bias + fraction * (
                    cfg.takeoff_rotate_rudder_bias - cfg.takeoff_low_speed_rudder_bias
                )
                # The propeller bias was identified in calm air. Subtract the
                # runway wind-vane moment while the nosewheel still steers.
                crosswind_bias = yaw_damping = 0.0
                if on_ground(snapshot) and crosswind_from_right_kt != 0.0:
                    speed_fraction = min(1.0, max(0.0, number(snapshot, "ground.speed_mps") / 12.0))
                    crosswind_gain = 0.085 + 0.055 * speed_fraction
                    crosswind_bias = (
                        crosswind_gain * crosswind_from_right_kt * (1.0 - 0.5 * fraction**2)
                    )
                    yaw_damping = clip(0.035 * number(snapshot, "rates.yaw_deg_s"), 0.18)
                ff = throttle_command * (bias - crosswind_bias) - yaw_damping
            else:
                ff = cfg.ari_gain * roll_command
            ff *= cfg.preview_authority
            force, trace = self._axis.step(perceived_error_deg, dt_s, modulation)
            assert mapping.gain_ratio_per_n is not None and mapping.sign is not None
            request = ff + mapped_force(
                force, mapping.gain_ratio_per_n, mapping.sign, mapping.bias, mapping.deadzone_n
            )
            command = self._pedal.step(request, dt_s)
        except ValueError:
            self.reset()
            raise
        self._previous = snapshot
        trace.update(
            ground_regime=ground,
            decrab_active=decrab_active,
            urgency=urgency,
            crosswind_from_right_kt=crosswind_from_right_kt,
            feedforward=ff,
            requested_command=request,
            command=command,
        )
        return command, trace
