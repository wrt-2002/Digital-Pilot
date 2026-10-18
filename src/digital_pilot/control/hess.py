from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any

from digital_pilot.control.hess_config import HessParameters, HessPitchMapping
from digital_pilot.control.hess_core import HessPilotCore
from digital_pilot.control.models import BaseControlModel, ControlModel
from digital_pilot.types import AircraftStateSnapshot, ControlOutput, FlightGuidanceCommand


class HessCalibrationError(RuntimeError):
    """The modeled pilot force cannot be mapped without explicit calibration."""


@dataclass(frozen=True)
class _PitchMappingResult:
    output_ratio: float
    requested_ratio: float
    amplitude_limit_hit: bool
    rate_limit_hit: bool


def _pitch_deg(snapshot: AircraftStateSnapshot) -> float:
    value = snapshot.signals.get("attitude.pitch_deg")
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError("Hess requires semantic attitude.pitch_deg")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Hess actual pitch must be finite")
    return result


class HessControlModel(BaseControlModel):
    """Pitch-only Hess pilot adapted to the project's standard control interface."""

    control_model_id = "hess"
    input_schema = "FlightGuidanceCommand+AircraftStateSnapshot+dt/v2"
    parameter_schema = "hess/v1"
    timing_model = "fixed control loop"
    limitations: tuple[str, ...] = (
        "Pitch axis only; legacy controller owns roll/yaw/throttle",
        "Requires explicit force-to-inceptor calibration",
        "Research shadow model; not flight-certified",
    )

    def __init__(
        self,
        parameters: HessParameters,
        mapping: HessPitchMapping,
        legacy: ControlModel,
    ) -> None:
        self.parameters = parameters
        self.mapping = mapping
        self.legacy = legacy
        self.version = parameters.controller_version
        self.configuration_hash = hashlib.sha256(
            f"{parameters.configuration_hash}:{mapping.configuration_hash}".encode()
        ).hexdigest()
        self.core = HessPilotCore(parameters)
        self._previous_pitch_ratio: float | None = None
        self._last_aircraft_id: str | None = None
        self._last_identity_token: str | None = None
        self._last_simulator_time_s: float | None = None

    def reset(self) -> None:
        self.core = HessPilotCore(self.parameters)
        self._previous_pitch_ratio = None
        self._last_aircraft_id = None
        self._last_identity_token = None
        self._last_simulator_time_s = None

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        if dt_s is None or not math.isfinite(dt_s) or dt_s <= 0.0:
            raise ValueError("Hess requires an explicit finite positive timestep")
        if command.target.pitch_deg is None:
            raise ValueError("Hess requires a semantic pitch target")
        if not self.mapping.calibrated:
            raise HessCalibrationError(
                "Hess pitch calibration requires explicit gain and sign"
            )
        self._verify_continuity(snapshot)
        legacy_output = self.legacy.compute(command, snapshot, dt_s)
        return self.compute_with_legacy_output(command, snapshot, legacy_output, dt_s)

    def compute_with_legacy_output(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        legacy_output: ControlOutput,
        dt_s: float,
    ) -> ControlOutput:
        if not math.isfinite(dt_s) or dt_s <= 0.0:
            raise ValueError("Hess requires an explicit finite positive timestep")
        target_pitch = command.target.pitch_deg
        if target_pitch is None:
            raise ValueError("Hess requires a semantic pitch target")
        if not self.mapping.calibrated:
            raise HessCalibrationError(
                "Hess pitch calibration requires explicit gain and sign"
            )
        self._verify_continuity(snapshot)
        actual_pitch = _pitch_deg(snapshot)
        tracking_error = target_pitch - actual_pitch
        try:
            hess_state = self.core.step(tracking_error, dt_s)
        except ValueError:
            self.reset()
            raise
        pitch_mapping = self._map_pitch(hess_state.total_pilot_output_n, dt_s)
        pitch_ratio = pitch_mapping.output_ratio
        self._last_aircraft_id = snapshot.aircraft_id
        self._last_identity_token = snapshot.aircraft_identity_token
        self._last_simulator_time_s = snapshot.simulator_time_s
        return ControlOutput(
            control_model_id=self.control_model_id,
            pitch=pitch_ratio,
            roll=legacy_output.roll,
            yaw=legacy_output.yaw,
            throttle=legacy_output.throttle,
            metadata={
                "controller_version": self.version,
                "controller_config_hash": self.configuration_hash,
                "pilot_profile_id": self.parameters.profile_id,
                "pilot_profile_version": self.parameters.profile_version,
                "source_command_id": command.command_id,
                "mission_phase": command.phase,
                "target_pitch_deg": target_pitch,
                "actual_pitch_deg": actual_pitch,
                "tracking_error_deg": tracking_error,
                "hess_raw_pilot_output_n": hess_state.unconstrained_pilot_output_n,
                "hess_limited_pilot_output_n": hess_state.total_pilot_output_n,
                "hess_force_limit_hit": hess_state.pilot_output_limit_hit,
                "hess_force_clipped_n": hess_state.pilot_output_clipped_n,
                "hess_pitch_requested_before_limits": pitch_mapping.requested_ratio,
                "hess_mapped_pitch": pitch_ratio,
                "hess_pitch_amplitude_limit_hit": pitch_mapping.amplitude_limit_hit,
                "hess_pitch_rate_limit_hit": pitch_mapping.rate_limit_hit,
                "hess_state": hess_state.model_dump(mode="json"),
                "legacy_control_model_id": legacy_output.control_model_id,
                "axis_ownership": {
                    "pitch": "hess",
                    "roll": legacy_output.control_model_id,
                    "yaw": legacy_output.control_model_id,
                    "throttle": legacy_output.control_model_id,
                },
            },
        )

    def _verify_continuity(self, snapshot: AircraftStateSnapshot) -> None:
        if self._last_aircraft_id is not None and snapshot.aircraft_id != self._last_aircraft_id:
            self.reset()
            raise ValueError("Hess aircraft identity changed; controller reset")
        if (
            self._last_identity_token is not None
            and snapshot.aircraft_identity_token is not None
            and snapshot.aircraft_identity_token != self._last_identity_token
        ):
            self.reset()
            raise ValueError("Hess aircraft identity token changed; controller reset")
        if (
            self._last_simulator_time_s is not None
            and snapshot.simulator_time_s is not None
            and snapshot.simulator_time_s <= self._last_simulator_time_s
        ):
            self.reset()
            raise ValueError("Hess simulator time did not advance; controller reset")

    def _map_pitch(self, force_n: float, dt_s: float) -> _PitchMappingResult:
        if not math.isfinite(force_n):
            raise ValueError("Hess pilot output must be finite")
        mapping = self.mapping
        assert mapping.pitch_gain_ratio_per_n is not None
        assert mapping.pitch_sign is not None
        effective_force = 0.0 if abs(force_n) <= mapping.pitch_deadzone_n else force_n
        requested_before_limits = (
            effective_force * mapping.pitch_gain_ratio_per_n * mapping.pitch_sign
            + mapping.pitch_bias
        )
        requested = max(
            -mapping.pitch_limit,
            min(mapping.pitch_limit, requested_before_limits),
        )
        amplitude_limit_hit = not math.isclose(
            requested,
            requested_before_limits,
            rel_tol=0.0,
            abs_tol=1.0e-12,
        )
        before_rate_limit = requested
        if mapping.pitch_rate_limit_per_s is not None and self._previous_pitch_ratio is not None:
            maximum_delta = mapping.pitch_rate_limit_per_s * dt_s
            requested = max(
                self._previous_pitch_ratio - maximum_delta,
                min(self._previous_pitch_ratio + maximum_delta, requested),
            )
        rate_limit_hit = not math.isclose(
            requested,
            before_rate_limit,
            rel_tol=0.0,
            abs_tol=1.0e-12,
        )
        self._previous_pitch_ratio = float(requested)
        return _PitchMappingResult(
            output_ratio=float(requested),
            requested_ratio=float(requested_before_limits),
            amplitude_limit_hit=amplitude_limit_hit,
            rate_limit_hit=rate_limit_hit,
        )


class ShadowCompareControlModel(BaseControlModel):
    control_model_id = "shadow_compare"
    timing_model = "fixed control loop; zero-write comparison"

    def __init__(self, legacy: ControlModel, hess: HessControlModel) -> None:
        self.legacy = legacy
        self.hess = hess
        self.version = hess.version

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        legacy_output = self.legacy.compute(command, snapshot, dt_s)
        if dt_s is None:
            raise ValueError("Shadow comparison requires an explicit timestep")
        hess_output = self.hess.compute_with_legacy_output(
            command,
            snapshot,
            legacy_output,
            dt_s,
        )
        deltas: dict[str, float] = {
            "pitch": hess_output.pitch - legacy_output.pitch,
            "roll": hess_output.roll - legacy_output.roll,
            "yaw": hess_output.yaw - legacy_output.yaw,
        }
        if hess_output.throttle is not None and legacy_output.throttle is not None:
            deltas["throttle"] = hess_output.throttle - legacy_output.throttle
        metadata: dict[str, Any] = {
            "simulator_write_authorized": False,
            "legacy_output": legacy_output.model_dump(mode="json"),
            "hess_output": hess_output.model_dump(mode="json"),
            "deltas": deltas,
            "source_command_id": command.command_id,
        }
        return ControlOutput(
            control_model_id=self.control_model_id,
            pitch=hess_output.pitch,
            roll=hess_output.roll,
            yaw=hess_output.yaw,
            throttle=hess_output.throttle,
            metadata=metadata,
        )
