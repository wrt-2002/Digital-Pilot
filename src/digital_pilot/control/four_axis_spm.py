"""Offline four-axis structural pilot, driven solely by semantic observations and targets."""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import (
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from digital_pilot import behavior
from digital_pilot.control.c172_ias import IAS, ast_control_ias
from digital_pilot.control.energy_inceptor import (
    PulsedEnergyInceptorConfig,
    PulsedThrottleTrimController,
    ThrottleRegime,
)
from digital_pilot.control.hess_config import HessParameters, HessPitchMapping
from digital_pilot.control.hess_core import HessRuntimeModulation
from digital_pilot.control.hess_yaw import (
    BoundedInceptor,
    HessYawConfig,
    HessYawControlModel,
    PerceivedHessAxis,
    check_sample,
    hess_contract_input,
    mapped_force,
)
from digital_pilot.control.lateral_guidance import BankReference, LateralGuidance
from digital_pilot.control.lateral_state import number, on_ground
from digital_pilot.control.perceptual_gate import (
    AsynchronousPerceptualGate,
    ChannelName,
    PerceptualGateConfig,
    SPMContract,
)
from digital_pilot.control.roll_config import HessRollManifest, LateralIntent
from digital_pilot.control.tactical_scheduler import (
    FLARE_PITCH_MAX_DEG,
    FLARE_PITCH_MIN_DEG,
    TacticalControlMode,
    TacticalScheduleDirective,
)
from digital_pilot.full_mission import MissionGuidance, MissionPhaseState
from digital_pilot.types import AircraftStateSnapshot, ControlOutput


class FourAxisScheduleOverride(SPMContract):
    """Optional external directives. Unspecified fields use the nominal mission values."""

    scan_intervals_s: dict[ChannelName, Annotated[float, Field(gt=0)]] | None = None
    throttle_regime: ThrottleRegime | None = None
    decrab_active: bool | None = None
    urgency: float | None = Field(default=None, ge=0, le=1)
    resolved_pitch_reference_deg: float | None = None
    crosswind_from_right_kt: float = Field(default=0.0, ge=-15, le=15)
    modulation: HessRuntimeModulation | None = None
    bypass_internal_flare_preview: bool = False


class FourAxisSPMConfig(SPMContract):
    controller_version: str = "1.0.0-ast"
    calibration_status: Literal["candidate_offline_only", "approved_for_simulator_live"] = (
        "candidate_offline_only"
    )
    core_period_s: float = Field(default=0.02, gt=0, le=0.1)
    maximum_sample_gap_s: float = Field(default=0.30, gt=0, le=2)
    pitch_parameters: HessParameters
    pitch_mapping: HessPitchMapping
    pitch_rate_limit_per_s: float = Field(default=0.40, gt=0, le=5)
    pitch_acceleration_limit_per_s2: float = Field(default=1.20, gt=0, le=20)
    turn_lift_gain_deg_per_g: float = Field(default=5.345, ge=0, le=30)
    flare_reference_agl_ft: float = Field(default=20, gt=2, le=80)
    flare_preview_pitch_deg: float = Field(default=4.5, ge=0, le=15)
    flare_rate_preview_s: float | None = Field(default=None, gt=0)
    flare_height_tau_s: float = Field(default=2.0, gt=0)
    rotation_preview_pitch_deg: float = Field(default=2.0, ge=0, le=15)
    rotation_preview_hold_agl_ft: float = Field(default=25.0, ge=0, le=100)
    rotation_preview_release_agl_ft: float = Field(default=100.0, gt=0, le=500)
    pitch_preview_gain: float = Field(default=0.35, ge=0, le=5)
    dynamic_pressure_reference_kt: float | None = Field(default=None, gt=0)
    roll_manifest: HessRollManifest
    roll_preview_gain_s: float = Field(default=0.25, ge=0, le=5)
    yaw_config: HessYawConfig
    energy_config: PulsedEnergyInceptorConfig
    perceptual_gate: PerceptualGateConfig

    @model_serializer(mode="wrap")
    def serialize_config(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        # Archived desktop profiles fingerprint the serialized config.
        fields: dict[str, Any] = handler(self)
        if self.flare_rate_preview_s is None:
            fields.pop("flare_rate_preview_s", None)
        return fields

    @field_validator("pitch_parameters", mode="before")
    @classmethod
    def strict_parameters(cls, value: object) -> HessParameters:
        return HessParameters.model_validate(hess_contract_input(value), strict=True)

    @field_validator("pitch_mapping", mode="before")
    @classmethod
    def strict_pitch_mapping(cls, value: object) -> HessPitchMapping:
        return HessPitchMapping.model_validate(hess_contract_input(value), strict=True)

    @field_validator("roll_manifest", mode="before")
    @classmethod
    def strict_roll_manifest(cls, value: object) -> HessRollManifest:
        return HessRollManifest.model_validate(hess_contract_input(value), strict=True)

    @model_validator(mode="after")
    def common_core_clock(self) -> FourAxisSPMConfig:
        if not (
            self.core_period_s
            == self.yaw_config.core_period_s
            == self.roll_manifest.execution.core_period_s
        ):
            raise ValueError("Pitch, roll and yaw must share a fixed core period")
        if self.rotation_preview_release_agl_ft <= self.rotation_preview_hold_agl_ft:
            raise ValueError("Rotation preview release height must exceed hold height")
        return self


_NOMINAL_POWER: dict[MissionPhaseState, ThrottleRegime] = {
    MissionPhaseState.TAKEOFF_ROLL: "TAKEOFF_FULL_POWER",
    MissionPhaseState.ROTATE: "TAKEOFF_FULL_POWER",
    MissionPhaseState.INITIAL_CLIMB: "TAKEOFF_FULL_POWER",
    MissionPhaseState.GO_AROUND: "GO_AROUND_FULL_POWER",
    MissionPhaseState.APPROACH: "APPROACH",
    MissionPhaseState.DESCENT: "DESCENT",
    MissionPhaseState.FLARE: "FLARE_IDLE",
    MissionPhaseState.TOUCHDOWN: "GROUND_IDLE",
    MissionPhaseState.ROLLOUT: "GROUND_IDLE",
}


class FourAxisPilotController:
    control_model_id = "dm_4axis_spm"

    def __init__(self, config: FourAxisSPMConfig) -> None:
        if not config.pitch_mapping.calibrated or not config.roll_manifest.mapping.calibrated:
            raise ValueError("Direct control requires explicit pitch and roll gain/sign mappings")
        self.config = config
        self._hash = config.configuration_hash
        self.reset()

    def reset(self) -> None:
        cfg = self.config
        execution = cfg.roll_manifest.execution
        self._pitch = PerceivedHessAxis(cfg.pitch_parameters, cfg.core_period_s)
        self._roll = PerceivedHessAxis(cfg.roll_manifest.parameters, cfg.core_period_s)
        pitch_rate = min(
            cfg.pitch_rate_limit_per_s,
            cfg.pitch_mapping.pitch_rate_limit_per_s or cfg.pitch_rate_limit_per_s,
        )
        self._stick_pitch = BoundedInceptor(
            cfg.pitch_mapping.pitch_limit, pitch_rate, cfg.pitch_acceleration_limit_per_s2
        )
        self._stick_roll = BoundedInceptor(
            execution.output_limit,
            execution.output_rate_per_s,
            execution.output_acceleration_per_s2,
        )
        self._yaw = HessYawControlModel(cfg.yaw_config)
        self._energy = PulsedThrottleTrimController(cfg.energy_config)
        self._gate = AsynchronousPerceptualGate(cfg.perceptual_gate)
        self._lateral = LateralGuidance(cfg.roll_manifest.guidance)
        self._previous: AircraftStateSnapshot | None = None
        self._pitch_reference: float | None = None
        self._flare_preview_reference: float | None = None
        self._rotation_at_liftoff_deg = 0.0
        self._initial_climb_highest_agl_ft = 0.0
        self._channel_uncertainties: dict[ChannelName, float] = {}

    @property
    def channel_uncertainties(self) -> dict[ChannelName, float]:
        """Uncertainty from the last delivered samples, for the next tactical update."""
        return self._channel_uncertainties.copy()

    def _reference_rate(self, reference: float, dt_s: float, flare_horizon: float | None) -> float:
        previous = self._pitch_reference if self._pitch_reference is not None else reference
        if flare_horizon is None:
            self._flare_preview_reference = None
            return (reference - previous) / dt_s

        # Seed roundout from the preceding approach reference. The exact first-order
        # increment spreads a target step over physical time instead of a single frame.
        if self._flare_preview_reference is not None:
            previous = self._flare_preview_reference
        change = -math.expm1(-dt_s / flare_horizon) * (reference - previous)
        self._flare_preview_reference = previous + change
        return change / dt_s

    def _nominal_lateral(
        self, guidance: MissionGuidance, ground: bool, target_heading: float
    ) -> LateralIntent:
        mode = self.config.roll_manifest.guidance.mode
        if ground or mode == "wings_level":
            return LateralIntent(mode="wings_level")
        if guidance.target_roll_deg or mode == "bank_hold":
            return LateralIntent(mode="bank_hold", bank_deg=guidance.target_roll_deg)
        if mode == "path_follow":
            raise ValueError("Path following requires a lateral_intent with a route leg")
        return LateralIntent(mode="heading_hold", heading_magnetic_deg=target_heading)

    def _pitch_preview(
        self,
        phase: MissionPhaseState,
        base: float,
        bank: BankReference,
        ground: bool,
        agl: float,
        ias: float,
        *,
        resolved_flare: bool = False,
    ) -> dict[str, float]:
        cfg = self.config
        turn = (
            0.0
            if ground
            else cfg.turn_lift_gain_deg_per_g * (1 / math.cos(math.radians(bank.reference_deg)) - 1)
        )
        flare = rotation = 0.0
        if resolved_flare:
            base = min(FLARE_PITCH_MAX_DEG, max(FLARE_PITCH_MIN_DEG, base))
            turn = 0.0
        elif not ground and phase in (MissionPhaseState.APPROACH, MissionPhaseState.FLARE):
            height_fraction = min(1.0, max(0.0, agl / cfg.flare_reference_agl_ft))
            # Nominal flare pitch is K(1-h/h0). Predict h over a lookahead which
            # grows from zero at flare entry, using the exponential flare height law.
            lookahead_s = cfg.pitch_preview_gain * (1 - height_fraction)
            predicted_height = height_fraction * math.exp(-lookahead_s / cfg.flare_height_tau_s)
            flare = cfg.flare_preview_pitch_deg * (1 - predicted_height)
        if phase in (MissionPhaseState.TAKEOFF_ROLL, MissionPhaseState.ROTATE):
            vr = cfg.yaw_config.rotation_speed_kt
            rotation = cfg.rotation_preview_pitch_deg * min(1.0, max(0.0, (ias / vr - 0.8) / 0.2))
            self._rotation_at_liftoff_deg = rotation if phase is MissionPhaseState.ROTATE else 0.0
            self._initial_climb_highest_agl_ft = 0.0
        elif phase is MissionPhaseState.INITIAL_CLIMB and not ground:
            self._initial_climb_highest_agl_ft = max(self._initial_climb_highest_agl_ft, agl)
            release = (self._initial_climb_highest_agl_ft - cfg.rotation_preview_hold_agl_ft) / (
                cfg.rotation_preview_release_agl_ft - cfg.rotation_preview_hold_agl_ft
            )
            rotation = self._rotation_at_liftoff_deg * (1.0 - min(1.0, max(0.0, release)))
        else:
            self._rotation_at_liftoff_deg = 0.0
            self._initial_climb_highest_agl_ft = 0.0
        return {
            "base_reference_deg": base,
            "turn_lift_deg": turn,
            "rotation_preview_deg": rotation,
            "flare_preview_deg": flare,
            "reference_deg": base + turn + rotation + flare,
        }

    def step(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        *,
        lateral_intent: LateralIntent | None = None,
        schedule: FourAxisScheduleOverride | TacticalScheduleDirective | None = None,
    ) -> ControlOutput:
        try:
            return self._step(
                guidance, snapshot, dt_s, lateral_intent, schedule or FourAxisScheduleOverride()
            )
        except ValueError:
            # A rejected observation must never leave partial axis, gaze or trim history.
            self.reset()
            raise

    def _step(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        intent: LateralIntent | None,
        schedule: FourAxisScheduleOverride | TacticalScheduleDirective,
    ) -> ControlOutput:
        cfg, roll_cfg = self.config, self.config.roll_manifest
        gap = min(
            cfg.maximum_sample_gap_s,
            cfg.yaw_config.maximum_sample_gap_s,
            roll_cfg.execution.maximum_sample_gap_s,
        )
        check_sample(self._previous, snapshot, dt_s, gap)
        observation = snapshot
        ground = on_ground(observation)
        agl = number(observation, "altitude.agl_ft")
        raw_ias = number(observation, IAS)
        phase = guidance.phase
        target_heading = guidance.target_heading_deg
        target_speed = guidance.target_airspeed_kt
        target_altitude = guidance.target_altitude_ft
        tactical = schedule if isinstance(schedule, TacticalScheduleDirective) else None
        if tactical is not None:
            if tactical.mode is TacticalControlMode.FLARE_DECRAB_PREVIEW:
                phase = MissionPhaseState.FLARE
            elif tactical.mode is TacticalControlMode.PROACTIVE_GO_AROUND:
                phase, target_altitude = MissionPhaseState.GO_AROUND, None
            target_heading = tactical.resolved_target_heading_deg
            target_speed = tactical.resolved_target_airspeed_kt
            if tactical.resolved_bank_reference_deg is not None:
                intent = LateralIntent(
                    mode="bank_hold", bank_deg=tactical.resolved_bank_reference_deg
                )
        ias = ast_control_ias(
            observation,
            ground_takeoff=guidance.phase is MissionPhaseState.TAKEOFF_ROLL,
        )
        if ias != raw_ias:
            snapshot = observation.model_copy(update={"signals": {**observation.signals, IAS: ias}})
        actual_bank = number(snapshot, "attitude.roll_deg")
        beta = number(snapshot, "aero.sideslip_deg")
        if abs(
            number(snapshot, "rates.roll_deg_s")
        ) > roll_cfg.execution.maximum_roll_rate_deg_s or (
            not ground and abs(beta) > roll_cfg.execution.maximum_sideslip_deg
        ):
            raise ValueError("Roll rate or sideslip envelope exceeded")
        decrab = schedule.decrab_active or False
        urgency = schedule.urgency or 0.0
        raw_yaw = self._yaw.raw_tracking_error(
            snapshot, target_heading_deg=target_heading, decrab_active=decrab
        )
        previous_bank = self._lateral.reference
        bank = self._lateral.step(
            intent or self._nominal_lateral(guidance, ground, target_heading),
            snapshot,
            dt_s,
            approach=phase in (MissionPhaseState.APPROACH, MissionPhaseState.FLARE),
        )
        bank_rate = (
            bank.reference_deg - (actual_bank if previous_bank is None else previous_bank)
        ) / dt_s
        base = schedule.resolved_pitch_reference_deg
        resolved_flare = base is not None and (
            phase is MissionPhaseState.FLARE
            or isinstance(schedule, FourAxisScheduleOverride)
            and schedule.bypass_internal_flare_preview
        )
        preview = self._pitch_preview(
            phase,
            guidance.target_pitch_deg if base is None else base,
            bank,
            ground,
            agl,
            ias,
            resolved_flare=resolved_flare,
        )
        reference = preview["reference_deg"]
        flare_horizon = (
            cfg.flare_rate_preview_s
            if resolved_flare and phase is MissionPhaseState.FLARE
            else None
        )
        pitch_rate = self._reference_rate(reference, dt_s, flare_horizon)
        # A falling flare reference can relax the feedback force without a nose-down preview.
        if resolved_flare:
            pitch_rate = max(0.0, pitch_rate)
        raw: dict[ChannelName, float] = {
            "pitch": reference
            - number(snapshot, "attitude.pitch_deg")
            - self._energy.trim_relief_deg,
            "roll": bank.reference_deg - actual_bank,
            "yaw": raw_yaw,
            "airspeed": target_speed - ias,
        }
        behavior.frame(observation)
        samples = self._gate.step(
            raw,
            {
                "pitch": self._pitch.core.last_internal_model_output,
                "roll": self._roll.core.last_internal_model_output,
                "yaw": self._yaw.internal_model_output,
                "airspeed": self._energy.predicted_airspeed_change_kt,
            },
            dt_s,
            scan_interval_overrides_s=schedule.scan_intervals_s,
        )
        self._channel_uncertainties = {key: sample.uncertainty for key, sample in samples.items()}
        modulation = schedule.modulation
        pitch_force, pitch_trace = self._pitch.step(
            samples["pitch"].perceived_error, dt_s, modulation
        )
        pitch_map = cfg.pitch_mapping
        assert pitch_map.pitch_sign is not None and pitch_map.pitch_gain_ratio_per_n is not None
        q_scale = 1.0
        if cfg.dynamic_pressure_reference_kt is not None:
            q_scale = min(2.0, max(0.5, (cfg.dynamic_pressure_reference_kt / max(ias, 1)) ** 2))
        # Preview is an equivalent force from reference rate. Bias is independent of q.
        pitch_gain = pitch_map.pitch_gain_ratio_per_n * q_scale
        preview_gain = (
            pitch_map.pitch_sign
            * pitch_gain
            * cfg.pitch_parameters.ke
            * (cfg.pitch_preview_gain if flare_horizon is None else flare_horizon)
        )
        pitch_ff = preview_gain * pitch_rate
        pitch_preview = pitch_ff
        if flare_horizon is not None:
            # Angular motion is available between visual scans. Counter it on the same
            # preview horizon, before the common stick rate and acceleration limits.
            rate_damping = -preview_gain * number(snapshot, "rates.pitch_deg_s")
            pitch_trace["rate_damping"] = rate_damping
            pitch_preview += rate_damping
        pitch = self._stick_pitch.step(
            pitch_preview
            + mapped_force(
                pitch_force,
                pitch_gain,
                pitch_map.pitch_sign,
                pitch_map.pitch_bias,
                pitch_map.pitch_deadzone_n,
            ),
            dt_s,
        )
        roll_force, roll_trace = self._roll.step(samples["roll"].perceived_error, dt_s, modulation)
        roll_map = roll_cfg.mapping
        assert roll_map.gain_ratio_per_n is not None and roll_map.sign is not None
        roll_ff = (
            roll_map.sign
            * roll_map.gain_ratio_per_n
            * roll_cfg.parameters.ke
            * cfg.roll_preview_gain_s
            * bank_rate
        )
        roll = self._stick_roll.step(
            roll_ff
            + mapped_force(
                roll_force,
                roll_map.gain_ratio_per_n,
                roll_map.sign,
                roll_map.bias,
                roll_map.deadzone_n,
            ),
            dt_s,
        )
        regime = schedule.throttle_regime or _NOMINAL_POWER.get(
            phase,
            "GROUND_IDLE" if ground else "CRUISE",
        )
        if (
            regime == "STEPPED_ENERGY"
            and phase is MissionPhaseState.APPROACH
            and cfg.energy_config.approach_fine_step_size is not None
        ):
            regime = "APPROACH"
        energy = self._energy.step(
            snapshot,
            dt_s,
            target_airspeed_kt=target_speed,
            target_altitude_ft=target_altitude,
            pitch_force_n=pitch_force,
            regime=regime,
            perceived_airspeed_error_kt=samples["airspeed"].perceived_error,
            approach_active=(
                phase is MissionPhaseState.APPROACH
                or tactical is not None
                and tactical.mode is TacticalControlMode.ENERGY_RECOVERY_INTERCEPT
            ),
            start_energy_recovery=(
                tactical is not None
                and tactical.mode is TacticalControlMode.ENERGY_RECOVERY_INTERCEPT
                and tactical.mode_changed
            ),
        )
        yaw, yaw_trace = self._yaw.step(
            samples["yaw"].perceived_error,
            snapshot,
            dt_s,
            roll_command=roll,
            throttle_command=energy.throttle,
            decrab_active=decrab,
            urgency=urgency,
            crosswind_from_right_kt=schedule.crosswind_from_right_kt,
            modulation=modulation,
        )
        pitch_trace.update(preview, rate_feedforward=pitch_ff, dynamic_pressure_scale=q_scale)
        roll_trace.update(
            reference_deg=bank.reference_deg, mode=bank.mode, rate_feedforward=roll_ff
        )
        trace: dict[str, Any] = {
            "configuration_hash": self._hash,
            "calibration_status": cfg.calibration_status,
            "axis_ownership": dict.fromkeys(
                ("pitch", "roll", "yaw", "throttle"), self.control_model_id
            ),
            "sequence": snapshot.sequence,
            "airspeed": {
                "raw_ias_kt": raw_ias,
                "control_ias_kt": ias,
                "source": "c172sp_ground_gauge_floor" if ias != raw_ias else "pilot_ias",
            },
            "urgency": urgency,
            "tactical_mode": tactical.mode.value if tactical is not None else None,
            "tactical_reason": tactical.reason if tactical is not None else None,
            "go_around_triggered": tactical.go_around_triggered if tactical is not None else False,
            "recommended_flap_ratio": (
                tactical.recommended_flap_ratio if tactical is not None else None
            ),
            "modulation": modulation.model_dump() if modulation is not None else None,
            "scan_intervals_s": schedule.scan_intervals_s,
            "perception": {k: s.model_dump() for k, s in samples.items()},
            "pitch": pitch_trace,
            "roll": roll_trace,
            "yaw": yaw_trace,
            "energy": energy.model_dump(),
        }
        self._previous, self._pitch_reference = snapshot, reference
        return ControlOutput(
            control_model_id=self.control_model_id,
            pitch=pitch,
            roll=roll,
            yaw=yaw,
            throttle=energy.throttle,
            metadata={self.control_model_id: trace},
        )
