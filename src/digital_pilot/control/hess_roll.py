"""Independent Hess roll state and a single final roll command limiter."""

from __future__ import annotations

import math
from typing import Any

from digital_pilot.control.hess_core import HessPilotCore, HessStepResult
from digital_pilot.control.lateral_guidance import clip
from digital_pilot.control.lateral_state import number
from digital_pilot.control.roll_config import HessRollManifest, RollExecutionConfig
from digital_pilot.types import AircraftStateSnapshot


class RollOutputComposer:
    def __init__(self, config: RollExecutionConfig) -> None:
        self.config = config
        self.reset()

    def reset(self) -> None:
        self.previous: float | None = None
        self.previous_rate = 0.0
        self.authority = 0.0

    def step(
        self, hess: float, legacy: float, dt_s: float, *, active: bool = True,
    ) -> tuple[float, dict[str, Any]]:
        cfg = self.config
        if not all(math.isfinite(x) for x in (hess, legacy, dt_s)) or dt_s <= 0:
            raise ValueError("Roll composition requires finite inputs and positive timestep")
        if cfg.composition in {"shadow", "legacy"}:
            return legacy, {"composition": cfg.composition, "authority": 0.0,
                            "final_command": legacy, "requested_command": legacy}
        if self.previous is None:
            self.previous = clip(legacy, cfg.output_limit)
        target_authority = cfg.blend_fraction if cfg.composition == "blend" else 1.0
        self.authority = (
            min(target_authority, self.authority + dt_s / cfg.authority_ramp_s) if active else 0.0
        )
        requested = (1 - self.authority) * legacy + self.authority * hess
        bounded = clip(requested, cfg.output_limit)
        desired_rate = (bounded - self.previous) / dt_s
        limited_rate = clip(desired_rate, cfg.output_rate_per_s)
        rate = self.previous_rate + clip(
            limited_rate - self.previous_rate, cfg.output_acceleration_per_s2 * dt_s
        )
        candidate = self.previous + rate * dt_s
        final = clip(candidate, cfg.output_limit)
        # At a hard boundary the amplitude constraint wins. Audit the actual derivative.
        actual_rate = (final - self.previous) / dt_s
        acceleration = (actual_rate - self.previous_rate) / dt_s
        trace = {
            "composition": cfg.composition, "authority": self.authority,
            "requested_command": requested, "final_command": final,
            "amplitude_limit_hit": abs(requested - bounded) > 1e-12,
            "rate_limit_hit": abs(desired_rate - limited_rate) > 1e-12,
            "acceleration_limit_hit": abs(limited_rate - rate) > 1e-12,
            "hard_boundary_override": abs(candidate - final) > 1e-12,
            "command_rate_per_s": actual_rate,
            "command_acceleration_per_s2": acceleration,
        }
        self.previous, self.previous_rate = final, actual_rate
        return final, trace


class HessRollControlModel:
    """Error is bank angle in degrees; output is an equivalent-force mapped ratio."""

    def __init__(self, manifest: HessRollManifest) -> None:
        if not manifest.mapping.calibrated:
            raise ValueError("Hess roll requires an explicit gain/sign mapping")
        self.manifest = manifest
        self.reset()

    def reset(self) -> None:
        self.core = HessPilotCore(self.manifest.parameters)
        self.accumulated_s = 0.0
        self.last_result: HessStepResult | None = None
        self.previous: AircraftStateSnapshot | None = None
        self.continuous_force_limit_s = 0.0
        self.maximum_continuous_force_limit_s = 0.0

    def step(
        self, reference_deg: float, snapshot: AircraftStateSnapshot, dt_s: float,
    ) -> tuple[float, dict[str, Any]]:
        cfg = self.manifest.execution
        if not math.isfinite(dt_s) or not 0 < dt_s <= cfg.maximum_sample_gap_s:
            self.reset()
            raise ValueError("Hess roll sample gap exceeds the supported interval")
        if not math.isfinite(reference_deg):
            raise ValueError("Hess roll reference must be finite")
        actual = number(snapshot, "attitude.roll_deg")
        rate = number(snapshot, "rates.roll_deg_s")
        beta = number(snapshot, "aero.sideslip_deg")
        if abs(rate) > cfg.maximum_roll_rate_deg_s or abs(beta) > cfg.maximum_sideslip_deg:
            raise ValueError("Hess roll rate/sideslip operating envelope exceeded")
        previous = self.previous
        if previous is not None and (
            snapshot.aircraft_id != previous.aircraft_id
            or snapshot.aircraft_identity_token != previous.aircraft_identity_token
            or snapshot.sequence <= previous.sequence
            or (previous.simulator_time_s is not None and (
                snapshot.simulator_time_s is None
                or snapshot.simulator_time_s <= previous.simulator_time_s
                or snapshot.simulator_time_s - previous.simulator_time_s
                > cfg.maximum_sample_gap_s + 1e-9
            ))
        ):
            self.reset()
            raise ValueError("Hess roll state continuity lost; reset")
        error = reference_deg - actual
        self.accumulated_s += dt_s
        steps = 0
        force_limit_duration_s = 0.0
        while self.accumulated_s + 1e-12 >= cfg.core_period_s:
            self.last_result = self.core.step(error, cfg.core_period_s)
            if self.last_result.pilot_output_limit_hit:
                force_limit_duration_s += cfg.core_period_s
                self.continuous_force_limit_s += cfg.core_period_s
                self.maximum_continuous_force_limit_s = max(
                    self.maximum_continuous_force_limit_s, self.continuous_force_limit_s
                )
            else:
                self.continuous_force_limit_s = 0.0
            self.accumulated_s -= cfg.core_period_s
            steps += 1
        self.accumulated_s = max(0.0, self.accumulated_s)
        result = self.last_result
        force = result.total_pilot_output_n if result is not None else 0.0
        force_hit = force_limit_duration_s > 0
        mapping = self.manifest.mapping
        assert mapping.gain_ratio_per_n is not None and mapping.sign is not None
        effective_force = 0.0 if abs(force) <= mapping.deadzone_n else force
        requested = mapping.sign * mapping.gain_ratio_per_n * effective_force + mapping.bias
        self.previous = snapshot
        return requested, {
            "controller_version": self.manifest.version,
            "controller_hash": self.manifest.configuration_hash,
            "reference_deg": reference_deg, "actual_deg": actual, "error_deg": error,
            "roll_rate_deg_s": rate, "sideslip_deg": beta,
            "raw_force_n": result.unconstrained_pilot_output_n if result else 0.0,
            "limited_force_n": force, "force_limit_hit": force_hit,
            "continuous_force_limit_s": self.continuous_force_limit_s,
            "maximum_continuous_force_limit_s": self.maximum_continuous_force_limit_s,
            "force_limit_duration_s": force_limit_duration_s,
            "core_advanced_s": steps * cfg.core_period_s,
            "mapped_command": requested, "core_steps": steps,
            "sample_dt_s": dt_s, "core_period_s": cfg.core_period_s,
            "state": result.model_dump(mode="json") if result else None,
        }
