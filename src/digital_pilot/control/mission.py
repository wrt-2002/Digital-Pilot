from __future__ import annotations

import hashlib
import json
import math

from digital_pilot.control.guidance import CognitiveTargetHold
from digital_pilot.control.hess import HessControlModel
from digital_pilot.control.hess_config import (
    HessMissionControlConfig,
    HessParameters,
    HessPitchMapping,
)
from digital_pilot.control.models import BaseControlModel
from digital_pilot.control.roll_config import HessRollManifest, LateralIntent, RollCalibration
from digital_pilot.control.roll_mission import MissionRollChannel
from digital_pilot.full_mission import (
    ClosedLoopMissionController,
    CognitiveMissionCoordinator,
    CognitiveMissionTrace,
    FullMissionConfig,
    MissionGuidance,
    MissionPhaseState,
    mission_pitch_reference,
)
from digital_pilot.types import (
    AircraftStateSnapshot,
    ControlOutput,
    FlightGuidanceCommand,
)


class _MissionLegacyDelegate(BaseControlModel):
    """Expose one already-computed mission output through the standard model seam."""

    control_model_id = "cykf08_closed_loop_v1"

    def __init__(self) -> None:
        self.current: ControlOutput | None = None

    def reset(self) -> None:
        self.current = None

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        del command, snapshot, dt_s
        if self.current is None:
            raise RuntimeError("Mission legacy control output is unavailable")
        return self.current


class HessMissionController:
    """Use Hess for pitch while retaining the reviewed mission controller on other axes."""

    def __init__(
        self,
        config: FullMissionConfig,
        parameters: HessParameters,
        mapping: HessPitchMapping,
        *,
        control_period_s: float = 0.1,
        cognitive_update_period_s: float = 0.5,
        guidance_valid_for_s: float = 1.0,
        pitch_reference_filter_tau_s: float = 0.35,
        live_write_approved: bool = False,
        calibration_id: str | None = None,
        legacy_pitch_feedforward: bool = False,
        hess_residual_limit: float = 0.05,
        mission_control: HessMissionControlConfig | None = None,
        roll_manifest: HessRollManifest | None = None,
        roll_calibration: RollCalibration | None = None,
        roll_live_write_approved: bool = False,
        aircraft_package_hash: str | None = None,
        aircraft_file_hash: str | None = None,
        turn_lift_gain_deg_per_g: float | None = None,
    ) -> None:
        if not math.isfinite(control_period_s) or control_period_s <= 0.0:
            raise ValueError("Hess mission control period must be finite and positive")
        if not math.isfinite(cognitive_update_period_s) or cognitive_update_period_s <= 0.0:
            raise ValueError("Cognitive update period must be finite and positive")
        if guidance_valid_for_s <= cognitive_update_period_s:
            raise ValueError("Guidance validity must exceed the cognitive update period")
        if (
            not math.isfinite(pitch_reference_filter_tau_s)
            or pitch_reference_filter_tau_s <= 0.0
        ):
            raise ValueError("Pitch-reference filter time constant must be finite and positive")
        self.config = config
        self.control_period_s = float(control_period_s)
        self.cognitive_update_period_s = float(cognitive_update_period_s)
        self.guidance_valid_for_s = float(guidance_valid_for_s)
        self.pitch_reference_filter_tau_s = float(pitch_reference_filter_tau_s)
        self.turn_lift_gain_deg_per_g = turn_lift_gain_deg_per_g
        if live_write_approved and (not mapping.calibrated or not calibration_id):
            raise ValueError(
                "Live Hess approval requires a calibrated mapping and calibration ID"
            )
        self.live_write_approved = live_write_approved
        self.calibration_id = calibration_id
        if not math.isfinite(hess_residual_limit) or not 0.0 < hess_residual_limit <= 0.30:
            raise ValueError("Hess residual limit must be within 0..0.30")
        if mission_control is None:
            mission_control = HessMissionControlConfig(
                composition=(
                    "residual_over_legacy"
                    if legacy_pitch_feedforward
                    else "direct"
                ),
                authority_fraction=1.0,
                authority_ramp_s=0.0,
                residual_pitch_limit=hess_residual_limit,
                final_pitch_rate_limit_per_s=None,
                final_pitch_acceleration_limit_per_s2=None,
            )
        self.mission_control = mission_control
        self.legacy_pitch_feedforward = (
            mission_control.composition == "residual_over_legacy"
        )
        self.hess_residual_limit = mission_control.residual_pitch_limit
        self.legacy = ClosedLoopMissionController(config)
        self._delegate = _MissionLegacyDelegate()
        self.hess = HessControlModel(parameters, mapping, self._delegate)
        self.target_hold = CognitiveTargetHold()
        self.cognition = CognitiveMissionCoordinator()
        self.last_cognitive_trace: CognitiveMissionTrace | None = None
        self._last_guidance: MissionGuidance | None = None
        self._last_cognitive_update_s: float | None = None
        self._filtered_pitch_reference_deg: float | None = None
        self._applied_hess_authority_fraction = 0.0
        self._previous_final_pitch: float | None = None
        self._previous_final_pitch_rate = 0.0
        self._continuous_force_limit_s = 0.0
        self._maximum_continuous_force_limit_s = 0.0
        self.roll_channel: MissionRollChannel | None = None
        if roll_manifest is not None:
            if control_period_s > roll_manifest.execution.maximum_sample_gap_s:
                raise ValueError("Control period exceeds roll maximum sample gap")
            context_hash = hashlib.sha256(json.dumps({
                "mission": config.model_dump(mode="json"),
                "pitch_parameters": parameters.model_dump(mode="json"),
                "pitch_mapping": mapping.model_dump(mode="json"),
                "pitch_composition": mission_control.model_dump(mode="json"),
                "control_period_s": control_period_s,
                "cognitive_update_period_s": cognitive_update_period_s,
                "guidance_valid_for_s": guidance_valid_for_s,
                "pitch_reference_filter_tau_s": pitch_reference_filter_tau_s,
            }, sort_keys=True).encode()).hexdigest()
            self.roll_channel = MissionRollChannel(
                roll_manifest, context_hash=context_hash, calibration=roll_calibration,
                live_approved=roll_live_write_approved, aircraft_id=config.aircraft_id,
                aircraft_package_hash=aircraft_package_hash, aircraft_file_hash=aircraft_file_hash,
                mission_config=config,
            )

    def reset(self) -> None:
        if self.roll_channel is not None:
            self.roll_channel.reset()
        self.legacy.reset()
        self._delegate.reset()
        self.hess.reset()
        self.target_hold.reset()
        self._last_guidance = None
        self._last_cognitive_update_s = None
        self.last_cognitive_trace = None
        self._filtered_pitch_reference_deg = None
        self._applied_hess_authority_fraction = 0.0
        self._previous_final_pitch = None
        self._previous_final_pitch_rate = 0.0
        self._continuous_force_limit_s = 0.0
        self._maximum_continuous_force_limit_s = 0.0

    @property
    def live_write_ready(self) -> bool:
        """Whether this instance may pass the controlled-flight composition gate."""

        return bool(
            self.live_write_approved
            and self.calibration_id
            and self.hess.mapping.calibrated
            and (self.roll_channel is None or self.roll_channel.live_ready)
        )

    def compute(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        *,
        lateral_intent: LateralIntent | None = None,
    ) -> ControlOutput:
        if lateral_intent is not None and self.roll_channel is None:
            raise ValueError("Explicit lateral intent requires an enabled roll channel")
        # Perception and SOP/production selection are part of the actual control path:
        # if required QN-ACTR evidence is absent, evaluate() fails before Hess can write.
        trace = self.cognition.evaluate(snapshot, guidance)
        if trace.production_rule_id != guidance.source_rule_id:
            raise RuntimeError("Cognitive production selection differs from mission guidance")
        self.last_cognitive_trace = trace
        raw_pitch_reference = mission_pitch_reference(self.config, guidance, snapshot)
        current_time_s = (
            snapshot.simulator_time_s
            if snapshot.simulator_time_s is not None
            else snapshot.timestamp.timestamp()
        )
        semantic_changed = guidance != self._last_guidance
        update_due = (
            self._last_cognitive_update_s is None
            or current_time_s - self._last_cognitive_update_s
            >= self.cognitive_update_period_s
        )
        command = None
        if semantic_changed or update_due:
            command = guidance.to_flight_guidance(
                snapshot,
                valid_for_s=self.guidance_valid_for_s,
            )
        held_intent = self.target_hold.step(
            snapshot,
            command,
            current_phase=guidance.phase.value,
        )
        if command is not None:
            self._last_guidance = guidance
            self._last_cognitive_update_s = current_time_s
        roll_reference = (
            self.roll_channel.prepare(guidance, snapshot, dt_s, intent=lateral_intent)
            if self.roll_channel is not None else None
        )
        turn_lift_trace = {}
        gain = self.turn_lift_gain_deg_per_g
        if gain is not None:
            excess_load_factor = 0.0
            if guidance.phase is MissionPhaseState.CRUISE and roll_reference is not None:
                excess_load_factor = 1.0 / math.cos(math.radians(roll_reference)) - 1.0
            baseline_pitch = raw_pitch_reference
            offset = gain * excess_load_factor
            if offset != 0.0:
                raw_pitch_reference = mission_pitch_reference(
                    self.config, guidance, snapshot, cruise_pitch_offset_deg=offset,
                )
            turn_lift_trace["turn_lift_feedforward"] = {
                "gain_deg_per_g": gain,
                "bank_reference_deg": roll_reference,
                "excess_load_factor_g": excess_load_factor,
                "base_pitch_reference_deg": baseline_pitch,
                "requested_offset_deg": offset,
                "applied_offset_deg": raw_pitch_reference - baseline_pitch,
            }
        if self._filtered_pitch_reference_deg is None:
            pitch_reference = raw_pitch_reference
        else:
            alpha = 1.0 - math.exp(-dt_s / self.pitch_reference_filter_tau_s)
            pitch_reference = self._filtered_pitch_reference_deg + alpha * (
                raw_pitch_reference - self._filtered_pitch_reference_deg
            )
        self._filtered_pitch_reference_deg = float(pitch_reference)
        held_command = held_intent.model_copy(
            update={
                "target": held_intent.target.model_copy(
                    update={"pitch_deg": pitch_reference}
                )
            }
        )
        legacy_output = self.legacy.compute(
            guidance,
            snapshot,
            dt_s,
            pitch_reference_deg=pitch_reference,
            roll_reference_deg=roll_reference,
        )
        self._delegate.current = legacy_output
        output = self.hess.compute_with_legacy_output(
            held_command,
            snapshot,
            legacy_output,
            self.control_period_s,
        )
        force_limit_hit = bool(output.metadata.get("hess_force_limit_hit", False))
        if force_limit_hit:
            self._continuous_force_limit_s += dt_s
            self._maximum_continuous_force_limit_s = max(
                self._maximum_continuous_force_limit_s,
                self._continuous_force_limit_s,
            )
        else:
            self._continuous_force_limit_s = 0.0

        phase_name = guidance.phase.value
        scheduled_authority = self.mission_control.phase_authority_fractions.get(
            phase_name,
            self.mission_control.authority_fraction,
        )
        self._applied_hess_authority_fraction = self._ramp_authority(
            scheduled_authority,
            dt_s,
        )

        hess_unscaled_pitch = output.pitch
        hess_authority_scaled_pitch = (
            hess_unscaled_pitch * self._applied_hess_authority_fraction
        )
        final_pitch_requested = output.pitch
        hess_residual = output.pitch
        residual_limit_hit = False
        if self.legacy_pitch_feedforward:
            hess_residual = max(
                -self.hess_residual_limit,
                min(self.hess_residual_limit, hess_authority_scaled_pitch),
            )
            residual_limit_hit = not math.isclose(
                hess_residual,
                hess_authority_scaled_pitch,
                rel_tol=0.0,
                abs_tol=1.0e-12,
            )
            final_pitch_requested = legacy_output.pitch + hess_residual

        final_pitch_amplitude_limited = max(
            self.config.pitch_controller.minimum,
            min(self.config.pitch_controller.maximum, final_pitch_requested),
        )
        final_amplitude_limit_hit = not math.isclose(
            final_pitch_amplitude_limited,
            final_pitch_requested,
            rel_tol=0.0,
            abs_tol=1.0e-12,
        )
        final_pitch = final_pitch_amplitude_limited
        final_pitch_rate_requested_per_s = 0.0
        final_pitch_rate_after_rate_limit_per_s = 0.0
        final_pitch_rate_per_s = 0.0
        final_pitch_acceleration_per_s2 = 0.0
        final_rate_limit_hit = False
        final_acceleration_limit_hit = False
        final_pitch_before_acceleration_limit = final_pitch
        previous_final_pitch = self._previous_final_pitch
        if previous_final_pitch is not None:
            final_pitch_rate_requested_per_s = (
                final_pitch_amplitude_limited - previous_final_pitch
            ) / dt_s
            final_pitch_rate_after_rate_limit_per_s = final_pitch_rate_requested_per_s
            final_rate_limit = self.mission_control.final_pitch_rate_limit_per_s
            if final_rate_limit is not None:
                final_pitch_rate_after_rate_limit_per_s = max(
                    -final_rate_limit,
                    min(final_rate_limit, final_pitch_rate_requested_per_s),
                )
                final_rate_limit_hit = not math.isclose(
                    final_pitch_rate_after_rate_limit_per_s,
                    final_pitch_rate_requested_per_s,
                    rel_tol=0.0,
                    abs_tol=1.0e-12,
                )
            final_pitch_before_acceleration_limit = (
                previous_final_pitch + final_pitch_rate_after_rate_limit_per_s * dt_s
            )
            final_pitch_rate_per_s = final_pitch_rate_after_rate_limit_per_s
            final_acceleration_limit = (
                self.mission_control.final_pitch_acceleration_limit_per_s2
            )
            if final_acceleration_limit is not None:
                maximum_rate_delta = final_acceleration_limit * dt_s
                final_pitch_rate_per_s = max(
                    self._previous_final_pitch_rate - maximum_rate_delta,
                    min(
                        self._previous_final_pitch_rate + maximum_rate_delta,
                        final_pitch_rate_after_rate_limit_per_s,
                    ),
                )
                final_acceleration_limit_hit = not math.isclose(
                    final_pitch_rate_per_s,
                    final_pitch_rate_after_rate_limit_per_s,
                    rel_tol=0.0,
                    abs_tol=1.0e-12,
                )
            final_pitch_acceleration_per_s2 = (
                final_pitch_rate_per_s - self._previous_final_pitch_rate
            ) / dt_s
            final_pitch = previous_final_pitch + final_pitch_rate_per_s * dt_s
            final_pitch = max(
                self.config.pitch_controller.minimum,
                min(self.config.pitch_controller.maximum, final_pitch),
            )
        self._previous_final_pitch = float(final_pitch)
        self._previous_final_pitch_rate = float(final_pitch_rate_per_s)
        composed_output = output.model_copy(
            update={
                "pitch": final_pitch,
                "metadata": {
                    **output.metadata,
                    **turn_lift_trace,
                    "cognitive_trace_id": trace.trace_id,
                    "cognitive_snapshot_sequence": trace.snapshot_sequence,
                    "production_rule_id": trace.production_rule_id,
                    "calibration_id": self.calibration_id,
                    "raw_pitch_reference_deg": raw_pitch_reference,
                    "filtered_pitch_reference_deg": pitch_reference,
                    "legacy_pitch_reference_deg": pitch_reference,
                    "pitch_composition": (
                        "legacy_feedforward_plus_hess_residual"
                        if self.legacy_pitch_feedforward
                        else "hess_direct"
                    ),
                    "legacy_pitch_feedforward": legacy_output.pitch,
                    "hess_unscaled_pitch": hess_unscaled_pitch,
                    "hess_scheduled_authority_fraction": scheduled_authority,
                    "hess_applied_authority_fraction": (
                        self._applied_hess_authority_fraction
                    ),
                    "hess_authority_scaled_pitch": hess_authority_scaled_pitch,
                    "hess_pitch_residual": hess_residual,
                    "hess_residual_limit_hit": residual_limit_hit,
                    "final_pitch_before_limits": final_pitch_requested,
                    "final_pitch_amplitude_limit_hit": final_amplitude_limit_hit,
                    "final_pitch_rate_limit_hit": final_rate_limit_hit,
                    "final_pitch_before_acceleration_limit": (
                        final_pitch_before_acceleration_limit
                    ),
                    "final_pitch_acceleration_limit_hit": final_acceleration_limit_hit,
                    "final_pitch_rate_requested_per_s": (
                        final_pitch_rate_requested_per_s
                    ),
                    "final_pitch_rate_after_rate_limit_per_s": (
                        final_pitch_rate_after_rate_limit_per_s
                    ),
                    "final_pitch_rate_per_s": final_pitch_rate_per_s,
                    "final_pitch_acceleration_per_s2": (
                        final_pitch_acceleration_per_s2
                    ),
                    "final_pitch_command": final_pitch,
                    "hess_continuous_force_limit_s": self._continuous_force_limit_s,
                    "hess_maximum_continuous_force_limit_s": (
                        self._maximum_continuous_force_limit_s
                    ),
                    "hess_force_limit_warning": (
                        self._continuous_force_limit_s
                        >= self.mission_control.continuous_force_limit_warning_s
                    ),
                }
            }
        )

        return (
            self.roll_channel.finish(composed_output, dt_s)
            if self.roll_channel is not None else composed_output
        )

    def _ramp_authority(self, target: float, dt_s: float) -> float:
        if self.mission_control.composition == "direct":
            return 1.0
        ramp_s = self.mission_control.authority_ramp_s
        if ramp_s <= 0.0:
            return float(target)
        maximum_configured = max(
            self.mission_control.authority_fraction,
            *self.mission_control.phase_authority_fractions.values(),
        )
        maximum_delta = maximum_configured * dt_s / ramp_s
        return max(
            self._applied_hess_authority_fraction - maximum_delta,
            min(
                self._applied_hess_authority_fraction + maximum_delta,
                float(target),
            ),
        )
