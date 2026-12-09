"""Tactical phase selection and visual attention from semantic flight observations."""

from __future__ import annotations

import math
from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from digital_pilot import behavior
from digital_pilot.control.c172_ias import ast_control_ias
from digital_pilot.control.energy_inceptor import IAS_KINETIC_HEAD_FT_PER_KT_SQUARED
from digital_pilot.control.hess_core import HessRuntimeModulation
from digital_pilot.control.lateral_guidance import clip
from digital_pilot.control.lateral_state import number, on_ground
from digital_pilot.control.perceptual_gate import CHANNELS, ChannelName, SPMContract, finite_number
from digital_pilot.full_mission import MissionGuidance, MissionPhaseState, RunwayGeometry
from digital_pilot.types import AircraftStateSnapshot


class TacticalControlMode(StrEnum):
    GROUND_ROLL_ALIGNMENT = "GROUND_ROLL_ALIGNMENT"
    ROTATION_TRANSITION = "ROTATION_TRANSITION"
    CLIMB_SPEED_PRIORITY = "CLIMB_SPEED_PRIORITY"
    CRUISE_PATH_BALANCE = "CRUISE_PATH_BALANCE"
    ENERGY_RECOVERY_INTERCEPT = "ENERGY_RECOVERY_INTERCEPT"
    APPROACH_PATH_TRACK = "APPROACH_PATH_TRACK"
    FLARE_DECRAB_PREVIEW = "FLARE_DECRAB_PREVIEW"
    PROACTIVE_GO_AROUND = "PROACTIVE_GO_AROUND"


TacticalThrottleRegime = Literal[
    "TAKEOFF_FULL_POWER", "GO_AROUND_FULL_POWER", "FLARE_IDLE", "GROUND_IDLE", "STEPPED_ENERGY"
]
FLARE_PITCH_MIN_DEG = 2.5
FLARE_PITCH_MAX_DEG = 9.5
Positive = Annotated[float, Field(gt=0)]
PriorityWeights = tuple[Positive, Positive, Positive, Positive]

_DEFAULT_PRIORITIES: dict[TacticalControlMode, PriorityWeights] = {
    TacticalControlMode.GROUND_ROLL_ALIGNMENT: (0.12, 0.18, 0.38, 0.32),
    TacticalControlMode.ROTATION_TRANSITION: (0.40, 0.14, 0.20, 0.26),
    TacticalControlMode.CLIMB_SPEED_PRIORITY: (0.33, 0.16, 0.17, 0.34),
    TacticalControlMode.CRUISE_PATH_BALANCE: (0.27, 0.26, 0.22, 0.25),
    TacticalControlMode.ENERGY_RECOVERY_INTERCEPT: (0.17, 0.32, 0.15, 0.36),
    TacticalControlMode.APPROACH_PATH_TRACK: (0.30, 0.29, 0.18, 0.23),
    TacticalControlMode.FLARE_DECRAB_PREVIEW: (0.39, 0.15, 0.33, 0.13),
    TacticalControlMode.PROACTIVE_GO_AROUND: (0.36, 0.16, 0.15, 0.33),
}
_GROUND_PHASES = frozenset(
    {
        MissionPhaseState.BEFORE_TAKEOFF,
        MissionPhaseState.TAKEOFF_ROLL,
        MissionPhaseState.TOUCHDOWN,
        MissionPhaseState.ROLLOUT,
        MissionPhaseState.STOP,
    }
)
_CLIMB_PHASES = frozenset(
    {MissionPhaseState.INITIAL_CLIMB, MissionPhaseState.CLIMB, MissionPhaseState.GO_AROUND}
)
_APPROACH_PHASES = frozenset({MissionPhaseState.APPROACH, MissionPhaseState.FLARE})
_RECOVERY_PHASES = frozenset(
    {MissionPhaseState.RETURN, MissionPhaseState.DESCENT, MissionPhaseState.APPROACH}
)
_PHASE_URGENCY = {
    MissionPhaseState.TAKEOFF_ROLL: 0.10,
    MissionPhaseState.ROTATE: 0.20,
    MissionPhaseState.APPROACH: 0.16,
    MissionPhaseState.FLARE: 0.30,
    MissionPhaseState.GO_AROUND: 0.30,
}


class TacticalScheduleDirective(SPMContract):
    mode: TacticalControlMode
    mode_changed: bool
    urgency: float = Field(ge=0, le=1)
    specific_energy_error_ft: float
    energy_distribution_error_ft: float
    cross_track_error_m: float
    resolved_pitch_reference_deg: float
    resolved_target_airspeed_kt: float = Field(ge=0)
    resolved_target_heading_deg: float = Field(ge=0, lt=360)
    resolved_bank_reference_deg: float | None = Field(default=None, ge=-20, le=20)
    crosswind_from_right_kt: float = Field(default=0, ge=-15, le=15)
    throttle_regime: TacticalThrottleRegime
    decrab_active: bool
    go_around_triggered: bool
    recommended_flap_ratio: float | None = Field(default=None, ge=0, le=1)
    scan_intervals_s: dict[ChannelName, Positive]
    modulation: HessRuntimeModulation
    reason: str

    @field_validator("scan_intervals_s")
    @classmethod
    def all_channels_present(cls, value: dict[ChannelName, float]) -> dict[ChannelName, float]:
        if set(value) != set(CHANNELS):
            raise ValueError("Tactical scan intervals must cover all four channels")
        return value


class TacticalSchedulerConfig(SPMContract):
    # Disabling adaptation keeps tactical phase/safety decisions and uses a neutral scan.
    enabled: bool = True
    rotation_speed_kt: Positive = 55.0
    go_around_gate_agl_ft: Positive = 250.0
    instability_confirm_s: Positive = 1.0
    max_approach_cross_track_m: Positive = 60.0
    max_approach_speed_error_kt: Positive = 10.0
    max_approach_sink_fpm: Positive = 800.0
    max_approach_bank_deg: float = Field(default=20, gt=0, le=30)
    go_around_speed_kt: Positive = 75.0
    go_around_pitch_deg: float = Field(default=7.5, gt=0, le=12)
    flare_entry_agl_ft: Positive = 28.0
    flare_commit_agl_ft: Positive | None = None
    flare_speed_reduction_kt: float = Field(default=10.0, ge=0.0, le=20.0)
    energy_recovery_enter_ft: Positive = 80.0
    energy_recovery_exit_ft: Positive = 40.0
    intercept_offset_enter_m: Positive = 80.0
    intercept_offset_exit_m: Positive = 35.0
    mode_hold_min_s: Positive = 1.5
    approach_bank_limit_deg: float = Field(default=18, gt=0, le=20)
    tau_u_s: Positive = 0.6
    energy_norm_ft: Positive = 125.0
    cross_track_norm_m: Positive = 80.0
    airspeed_norm_kt: Positive = 15.0
    sideslip_norm_deg: Positive = 6.0
    dynamic_scan_intervals: bool = True
    base_scan_s: Positive = 0.22
    min_scan_s: Positive = 0.06
    max_scan_s: Positive = 0.80
    scan_tightening_gain: float = Field(default=0.20, ge=0, lt=1)
    uncertainty_salience_gain: float = Field(default=1.3, ge=0, le=10)
    tunnel_vision_gain: float = Field(default=0, ge=0, le=10)
    ke_urgency_gain: float = Field(default=0.10, ge=0, le=4)
    sigma_urgency_gain: float = Field(default=0.15, ge=0, le=1)
    neuromuscular_urgency_gain: float = Field(default=0.10, ge=0, le=2)
    remnant_urgency_gain: float = Field(default=0.10, ge=0, le=4)
    mode_priorities: dict[TacticalControlMode, PriorityWeights] = Field(
        default_factory=_DEFAULT_PRIORITIES.copy
    )

    @model_validator(mode="after")
    def valid_windows(self) -> TacticalSchedulerConfig:
        if not (
            self.energy_recovery_exit_ft < self.energy_recovery_enter_ft
            and self.intercept_offset_exit_m < self.intercept_offset_enter_m
            and (
                self.flare_commit_agl_ft is None
                or self.flare_commit_agl_ft < self.flare_entry_agl_ft
            )
            and self.flare_entry_agl_ft < self.go_around_gate_agl_ft
            and self.min_scan_s <= self.base_scan_s <= self.max_scan_s
        ):
            raise ValueError("Invalid tactical hysteresis, height gates, or scan limits")
        if set(self.mode_priorities) != set(TacticalControlMode) or any(
            not math.isclose(sum(row), 1.0, abs_tol=1e-9) for row in self.mode_priorities.values()
        ):
            raise ValueError("Each tactical mode needs four positive priorities summing to one")
        return self

    @classmethod
    def skilled(cls) -> TacticalSchedulerConfig:
        return cls()

    @classmethod
    def novice(cls) -> TacticalSchedulerConfig:
        return cls(
            base_scan_s=0.45,
            max_scan_s=1.20,
            tunnel_vision_gain=2.0,
            ke_urgency_gain=0.45,
            sigma_urgency_gain=0.35,
            neuromuscular_urgency_gain=0.45,
            remnant_urgency_gain=0.40,
        )


class TacticalModeAndAttentionScheduler:
    def __init__(
        self, config: TacticalSchedulerConfig, runway: RunwayGeometry | None = None
    ) -> None:
        self.config = config
        self.runway = runway
        self.reset()

    def reset(self) -> None:
        self._mode: TacticalControlMode | None = None
        self._urgency = 0.0
        self._unstable_s: dict[str, float] = {}
        self._recovered_s = 0.0
        self._go_around_reason: str | None = None

    def _select_mode(
        self,
        phase: MissionPhaseState,
        ground: bool,
        agl: float,
        ias: float,
        energy: float,
        cross: float,
        dt_s: float,
        instability: tuple[str, ...],
        *,
        flare_requested: bool,
    ) -> tuple[TacticalControlMode, str]:
        cfg = self.config
        mode = TacticalControlMode
        if self._go_around_reason is not None:
            return mode.PROACTIVE_GO_AROUND, self._go_around_reason

        self._unstable_s = {
            reason: self._unstable_s.get(reason, 0.0) + dt_s for reason in instability
        }
        confirmed = [
            reason
            for reason, elapsed in self._unstable_s.items()
            if elapsed + 1e-12 >= cfg.instability_confirm_s
        ]
        if confirmed:
            self._go_around_reason = ", ".join(confirmed)
            return mode.PROACTIVE_GO_AROUND, self._go_around_reason
        if flare_requested:
            return mode.FLARE_DECRAB_PREVIEW, "flare_entry"
        if phase in _RECOVERY_PHASES and not ground:
            if self._mode is mode.ENERGY_RECOVERY_INTERCEPT:
                within_exit = (
                    abs(energy) <= cfg.energy_recovery_exit_ft
                    and abs(cross) <= cfg.intercept_offset_exit_m
                )
                self._recovered_s = self._recovered_s + dt_s if within_exit else 0.0
                if self._recovered_s + 1e-12 < cfg.mode_hold_min_s:
                    return mode.ENERGY_RECOVERY_INTERCEPT, "recovery_hold"
            elif agl > cfg.go_around_gate_agl_ft and (
                abs(energy) >= cfg.energy_recovery_enter_ft
                or abs(cross) >= cfg.intercept_offset_enter_m
            ):
                self._recovered_s = 0.0
                return mode.ENERGY_RECOVERY_INTERCEPT, "energy_or_lateral_outside_capture"
        self._recovered_s = 0.0
        if phase is MissionPhaseState.ROTATE or (
            phase is MissionPhaseState.TAKEOFF_ROLL and ias >= cfg.rotation_speed_kt
        ):
            return mode.ROTATION_TRANSITION, "rotation"
        if ground and phase in _GROUND_PHASES:
            return mode.GROUND_ROLL_ALIGNMENT, "runway_alignment"
        if phase in _CLIMB_PHASES:
            return mode.CLIMB_SPEED_PRIORITY, "climb"
        if phase is MissionPhaseState.APPROACH:
            return mode.APPROACH_PATH_TRACK, "approach_capture"
        return mode.CRUISE_PATH_BALANCE, "nominal_path"

    def _scan_intervals(
        self, mode: TacticalControlMode, uncertainties: Mapping[ChannelName, float]
    ) -> dict[ChannelName, float]:
        cfg = self.config
        u = self._urgency
        exponent = 1 + cfg.tunnel_vision_gain * u
        cycle = cfg.base_scan_s * (1 - cfg.scan_tightening_gain * u)
        # Work in log space so positive priorities and large uncertainty cannot overflow.
        salience = {
            channel: math.log(priority)
            + math.log1p(cfg.uncertainty_salience_gain * min(uncertainties.get(channel, 0), 100))
            for channel, priority in zip(CHANNELS, cfg.mode_priorities[mode], strict=True)
        }
        peak = max(salience.values())
        weights = {
            channel: math.exp(exponent * (score - peak)) for channel, score in salience.items()
        }
        total = sum(weights.values())
        return {
            channel: cycle * total / max(4 * weight, cycle * total / cfg.max_scan_s)
            for channel, weight in weights.items()
        }

    def step(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        *,
        channel_uncertainties: Mapping[ChannelName, float] | None = None,
        crosswind_from_right_kt: float = 0.0,
    ) -> TacticalScheduleDirective:
        cfg = self.config
        if finite_number(dt_s, "dt_s") <= 0:
            raise ValueError("Tactical scheduler needs positive dt_s")
        if abs(finite_number(crosswind_from_right_kt, "crosswind")) > 15:
            raise ValueError("Nominal crosswind must be within the supported range")
        uncertainty = channel_uncertainties or {}
        for channel, value in uncertainty.items():
            if channel not in CHANNELS or finite_number(value, "uncertainty") < 0:
                raise ValueError("Invalid tactical channel uncertainty")

        phase = guidance.phase
        ground = on_ground(snapshot)
        ias = ast_control_ias(snapshot, ground_takeoff=phase is MissionPhaseState.TAKEOFF_ROLL)
        speed = finite_number(guidance.target_airspeed_kt, "target airspeed")
        if speed < 0:
            raise ValueError("Tactical target airspeed must be nonnegative")
        pitch = finite_number(guidance.target_pitch_deg, "target pitch")
        heading = finite_number(guidance.target_heading_deg, "target heading") % 360
        agl = number(snapshot, "altitude.agl_ft")
        flare_requested = not ground and (
            phase is MissionPhaseState.FLARE
            or (phase is MissionPhaseState.APPROACH and agl <= cfg.flare_entry_agl_ft)
        )
        if flare_requested:
            remaining = min(1.0, max(0.0, agl / cfg.flare_entry_agl_ft))
            speed = max(0.0, speed - cfg.flare_speed_reduction_kt * (1.0 - remaining))
        beta = number(snapshot, "aero.sideslip_deg")
        bank = number(snapshot, "attitude.roll_deg")
        vsi = number(snapshot, "vertical_speed.fpm")
        altitude = guidance.target_altitude_ft
        height_error = (
            0.0
            if altitude is None
            else finite_number(altitude, "target altitude") - number(snapshot, "altitude.msl_ft")
        )
        cross = 0.0
        if self.runway is not None:
            _, cross = self.runway.to_runway_frame(
                number(snapshot, "position.latitude_deg"),
                number(snapshot, "position.longitude_deg"),
            )
        speed_error = speed - ias
        kinetic = IAS_KINETIC_HEAD_FT_PER_KT_SQUARED * speed_error * (speed + ias)
        energy = finite_number(height_error + kinetic, "specific energy error")
        distribution = finite_number(height_error - kinetic, "energy distribution error")
        instability: tuple[str, ...] = ()
        if not ground and phase in _APPROACH_PHASES and agl <= cfg.go_around_gate_agl_ft:
            # An established flare may decelerate below its tracking target during roundout.
            # The C172 approach IAS floor, touchdown sink limit and overspeed still apply.
            settling = (
                self._mode is TacticalControlMode.FLARE_DECRAB_PREVIEW
                and flare_requested
                and cfg.flare_commit_agl_ft is not None
                and 0 <= agl <= cfg.flare_commit_agl_ft
                and ias >= 45.0
                and -min(400.0, cfg.max_approach_sink_fpm) < vsi <= 0.0
            )
            unstable_speed = speed_error < -cfg.max_approach_speed_error_kt or (
                speed_error > cfg.max_approach_speed_error_kt and not settling
            )
            instability = tuple(
                name
                for name, exceeds in (
                    ("cross_track", abs(cross) > cfg.max_approach_cross_track_m),
                    ("airspeed", unstable_speed),
                    ("sink_rate", vsi < -cfg.max_approach_sink_fpm),
                    ("bank", abs(bank) > cfg.max_approach_bank_deg),
                )
                if exceeds
            )

        previous = self._mode
        selected, reason = self._select_mode(
            phase,
            ground,
            agl,
            ias,
            energy,
            cross,
            dt_s,
            instability,
            flare_requested=flare_requested,
        )
        changed = selected is not previous
        self._mode = selected
        triggered = changed and selected is TacticalControlMode.PROACTIVE_GO_AROUND
        raw_urgency = min(
            1.0,
            (
                0.35 * abs(energy) / cfg.energy_norm_ft
                + 0.35 * abs(cross) / cfg.cross_track_norm_m
                + 0.20 * abs(speed_error) / cfg.airspeed_norm_kt
                + 0.10 * abs(beta) / cfg.sideslip_norm_deg
                + _PHASE_URGENCY.get(phase, 0.05)
            ),
        )
        urgency = self._urgency + (-math.expm1(-dt_s / cfg.tau_u_s)) * (raw_urgency - self._urgency)
        self._urgency = min(1.0, max(0.0, urgency))
        directive = self._directive(
            selected,
            changed,
            triggered,
            reason,
            phase,
            pitch,
            heading,
            speed,
            agl,
            vsi,
            speed_error,
            energy,
            distribution,
            cross,
            guidance.target_roll_deg,
            crosswind_from_right_kt,
            uncertainty,
        )
        if changed:
            behavior.frame(snapshot)
            details = {
                "previous_mode": previous,
                "mode": selected,
                "reason": reason,
                "urgency": self._urgency,
                "sequence": snapshot.sequence,
            }
            behavior.point("tactical", "mode_changed", **details)
            if triggered:
                behavior.point(
                    "tactical",
                    "go_around_triggered",
                    **details,
                    agl_ft=agl,
                    cross_track_m=cross,
                    ias_kt=ias,
                    vertical_speed_fpm=vsi,
                    bank_deg=bank,
                    instability_confirmed_s=max(self._unstable_s.values()),
                )
        return directive

    def _directive(
        self,
        selected: TacticalControlMode,
        changed: bool,
        triggered: bool,
        reason: str,
        phase: MissionPhaseState,
        pitch: float,
        heading: float,
        speed: float,
        agl: float,
        vsi: float,
        speed_error: float,
        energy: float,
        distribution: float,
        cross: float,
        desired_bank: float,
        crosswind: float,
        uncertainties: Mapping[ChannelName, float],
    ) -> TacticalScheduleDirective:
        cfg = self.config
        mode = TacticalControlMode
        regime: TacticalThrottleRegime = "STEPPED_ENERGY"
        bank_ref = None
        flare = selected is mode.FLARE_DECRAB_PREVIEW
        go_around = selected is mode.PROACTIVE_GO_AROUND
        if go_around:
            regime = "GO_AROUND_FULL_POWER"
            pitch = cfg.go_around_pitch_deg
            speed = cfg.go_around_speed_kt
            heading = self.runway.magnetic_heading_deg if self.runway is not None else heading
            bank_ref = 0.0
        elif flare:
            regime = "FLARE_IDLE"
            preview = -3.0 * math.expm1(-max(0.0, cfg.flare_entry_agl_ft - agl) / 13.0)
            pitch = min(
                FLARE_PITCH_MAX_DEG,
                max(FLARE_PITCH_MIN_DEG, 4.2 + 0.014 * (-100.0 - vsi) + preview),
            )
            heading = self.runway.magnetic_heading_deg if self.runway is not None else heading
        elif selected is mode.ROTATION_TRANSITION:
            regime = "TAKEOFF_FULL_POWER"
        elif selected is mode.GROUND_ROLL_ALIGNMENT:
            regime = (
                "TAKEOFF_FULL_POWER" if phase is MissionPhaseState.TAKEOFF_ROLL else "GROUND_IDLE"
            )
            bank_ref = clip(0.8 * crosswind, 5.0)
        elif selected is mode.CLIMB_SPEED_PRIORITY:
            regime = (
                "GO_AROUND_FULL_POWER"
                if phase is MissionPhaseState.GO_AROUND
                else "TAKEOFF_FULL_POWER"
            )
            pitch += clip(-0.15 * speed_error, 3.0)
        elif selected in (mode.ENERGY_RECOVERY_INTERCEPT, mode.APPROACH_PATH_TRACK):
            recovery = selected is mode.ENERGY_RECOVERY_INTERCEPT
            speed_pitch = pitch + clip(-0.12 * speed_error, 4.0)
            speed_weight = 0.70 if recovery else 0.30
            pitch = (1 - speed_weight) * pitch + speed_weight * speed_pitch
            if recovery:
                bank_ref = clip(
                    finite_number(desired_bank, "target bank") + clip(0.035 * cross, 6.0),
                    cfg.approach_bank_limit_deg,
                )
                if speed_error < -15.0:
                    pitch = max(0.0, pitch)

        u = self._urgency
        intervals = (
            self._scan_intervals(selected, uncertainties)
            if cfg.enabled and cfg.dynamic_scan_intervals
            else {}
        )
        modulation = (
            HessRuntimeModulation(
                ke_multiplier=1 + cfg.ke_urgency_gain * u,
                sigma_threshold_multiplier=max(0.1, 1 - cfg.sigma_urgency_gain * u),
                neuromuscular_freq_multiplier=1 + cfg.neuromuscular_urgency_gain * u,
                remnant_multiplier=1 + cfg.remnant_urgency_gain * u,
            )
            if cfg.enabled
            else HessRuntimeModulation()
        )
        return TacticalScheduleDirective(
            mode=selected,
            mode_changed=changed,
            urgency=u,
            specific_energy_error_ft=energy,
            energy_distribution_error_ft=distribution,
            cross_track_error_m=cross,
            resolved_pitch_reference_deg=pitch,
            resolved_target_airspeed_kt=speed,
            resolved_target_heading_deg=heading,
            resolved_bank_reference_deg=bank_ref,
            crosswind_from_right_kt=crosswind,
            throttle_regime=regime,
            decrab_active=flare,
            go_around_triggered=triggered,
            recommended_flap_ratio=0.333 if go_around else None,
            scan_intervals_s={
                channel: max(
                    cfg.min_scan_s, min(cfg.max_scan_s, intervals.get(channel, cfg.base_scan_s))
                )
                for channel in CHANNELS
            },
            modulation=modulation,
            reason=reason,
        )
