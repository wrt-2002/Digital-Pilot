"""Deterministic, coupled C172SP surrogate and AST controller ablations."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import numpy as np
import yaml
from numpy.typing import NDArray
from pydantic import Field, model_validator

from digital_pilot.control.c172_ias import C172_STEAM_ID
from digital_pilot.control.energy_inceptor import PulsedEnergyInceptorConfig
from digital_pilot.control.four_axis_spm import (
    FourAxisPilotController,
    FourAxisScheduleOverride,
    FourAxisSPMConfig,
)
from digital_pilot.control.hess_config import HessParameters, HessPitchMapping
from digital_pilot.control.hess_yaw import HessYawConfig, HessYawMapping
from digital_pilot.control.lateral_guidance import clip
from digital_pilot.control.perceptual_gate import (
    CHANNELS,
    PerceptualChannelConfig,
    PerceptualGateConfig,
    SPMContract,
    finite_number,
)
from digital_pilot.control.roll_config import HessRollManifest, LateralIntent
from digital_pilot.control.stability_analysis import (
    PITCH_DAMPING_RATIO,
    PITCH_GAIN_DEG_PER_RATIO,
    PITCH_MAPPING_RATIO_PER_N,
    PITCH_NATURAL_FREQUENCY_RAD_S,
    Proficiency,
    benchmark_pitch_parameters,
    proficiency_parameters,
)
from digital_pilot.control.tactical_scheduler import (
    TacticalControlMode,
    TacticalModeAndAttentionScheduler,
    TacticalScheduleDirective,
    TacticalSchedulerConfig,
)
from digital_pilot.full_mission import (
    ClosedLoopMissionController,
    FullMissionConfig,
    MissionGuidance,
    MissionPhaseState,
    RunwayGeometry,
)
from digital_pilot.types import AircraftStateSnapshot, ControlOutput

FIDELITY: Literal["offline_coupled_6dof_presim"] = "offline_coupled_6dof_presim"
FT_TO_M = 0.3048
KT_TO_MPS = 1852 / 3600
G = 9.80665
GLIDE_SLOPE = math.tan(math.radians(3))
TOUCHDOWN_AIM_M = 300.0
EPOCH = datetime(2000, 1, 1, tzinfo=UTC)

ScenarioId = Literal[
    "AST_1A_CALM_TAKEOFF",
    "AST_1B_CROSSWIND_TAKEOFF",
    "AST_2A_HIGH_ENERGY_OFFSET_APPROACH",
    "AST_2B_CROSSWIND_GUST_APPROACH",
]
Severity = Literal["recoverable", "go_around_boundary"]
ModelId = Literal[
    "M0_PID",
    "M1_Vanilla_Hess",
    "M2_PISPM_NoScheduler",
    "M3_DM_4Axis_Skilled",
    "M4_DM_4Axis_Novice",
    "M3_Fixed_DeltaT",
    "M3_Hold_Only",
]
Outcome = Literal[
    "climb_complete",
    "runway_excursion",
    "approach_reacquired",
    "landed",
    "go_around_complete",
    "unqualified_touchdown",
    "controller_envelope_exceeded",
    "time_limit",
]
COMPARISON_MODELS: tuple[ModelId, ...] = (
    "M0_PID",
    "M1_Vanilla_Hess",
    "M2_PISPM_NoScheduler",
    "M3_DM_4Axis_Skilled",
    "M4_DM_4Axis_Novice",
)
SKILLED_MODELS = ("M3_DM_4Axis_Skilled", "M3_Fixed_DeltaT", "M3_Hold_Only")
ABLATION_MODELS: tuple[ModelId, ...] = (*COMPARISON_MODELS, "M3_Fixed_DeltaT", "M3_Hold_Only")

# Command magnitude and slew (ratio/s) at the C172 desktop approach interface.
PID_APPROACH_LIMITS = {
    "pitch": (0.30, 0.35),
    "roll": (0.18, 0.40),
    "yaw": (0.50, 0.50),
    "throttle": (1.0, 0.80),
}
SEEDS = (10, 21, 32, 43, 54)
BENCHMARK_FILES = (
    "1a_calm_takeoff.yaml",
    "1b_crosswind_takeoff.yaml",
    "2a_high_energy_offset_approach.yaml",
    "2b_crosswind_gust_approach.yaml",
)
AXES = ("pitch", "roll", "yaw", "throttle")


class BenchmarkWind(SPMContract):
    speed_kt: float = Field(ge=0, le=24)
    direction_relative_deg: float = Field(ge=-180, le=180)
    gust_kt: float = Field(ge=0, le=12)
    gust_below_agl_ft: float | None = Field(default=None, gt=0)
    aloft_wind_fraction: float = Field(default=1, ge=0, le=1)

    @property
    def nominal_right_crosswind_kt(self) -> float:
        return self.speed_kt * math.sin(math.radians(self.direction_relative_deg))


class AstBenchmarkScenario(SPMContract):
    scenario_id: ScenarioId
    airport_icao: Literal["CYKF"]
    runway_id: Literal["26"]
    duration_s: float = Field(gt=0, le=300)
    terminal_extension_s: float = Field(default=0, ge=0, le=60)
    initial_along_m: float
    initial_cross_m: float
    initial_glide_offset_ft: float
    initial_ias_kt: float = Field(ge=0, le=100)
    initial_throttle: float = Field(ge=0, le=1)
    flap_ratio: float = Field(ge=0, le=1)
    target_ias_kt: float = Field(gt=0, le=100)
    rotation_speed_kt: float | None = Field(default=None, gt=0)
    climb_target_msl_ft: float | None = Field(default=None, gt=1054)
    wind: BenchmarkWind
    go_around_boundary_wind: BenchmarkWind | None = None
    severity: Severity | None = None

    @model_validator(mode="after")
    def compatible_initial_state(self) -> AstBenchmarkScenario:
        if self.is_takeoff:
            if (
                self.initial_along_m < 0
                or self.initial_ias_kt != 0
                or self.initial_glide_offset_ft != 0
                or self.rotation_speed_kt is None
                or self.climb_target_msl_ft is None
                or self.rotation_speed_kt >= self.target_ias_kt
            ):
                raise ValueError("Takeoff needs a stationary start and rotation/climb targets")
        elif (
            self.initial_along_m >= 0
            or self.initial_ias_kt <= 0
            or glide_agl_ft(self.initial_along_m) + self.initial_glide_offset_ft <= 0
            or self.rotation_speed_kt is not None
            or self.climb_target_msl_ft is not None
        ):
            raise ValueError("Approach needs an airborne start before the threshold")
        is_2b = self.scenario_id == "AST_2B_CROSSWIND_GUST_APPROACH"
        if is_2b != (self.go_around_boundary_wind is not None) or (
            not is_2b and self.severity is not None
        ):
            raise ValueError("Both wind presets are required for 2B only")
        return self

    @property
    def is_takeoff(self) -> bool:
        return self.scenario_id.startswith(("AST_1A_", "AST_1B_"))

    @property
    def condition(self) -> str:
        short = self.scenario_id.split("_")[1]
        if self.go_around_boundary_wind is not None:
            return f"{short}/{self.severity or 'recoverable'}"
        return short

    @property
    def active_wind(self) -> BenchmarkWind:
        if self.severity == "go_around_boundary":
            assert self.go_around_boundary_wind is not None
            return self.go_around_boundary_wind
        return self.wind

    @classmethod
    def load(cls, path: Path, *, severity: Severity | None = None) -> AstBenchmarkScenario:
        scenario = cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        if severity is not None:
            return cls.model_validate({**scenario.model_dump(), "severity": severity})
        return scenario


def load_benchmark_scenarios(root: Path) -> tuple[AstBenchmarkScenario, ...]:
    directory = root / "configs/flight_tests/ast_benchmark"
    scenarios = tuple(AstBenchmarkScenario.load(directory / name) for name in BENCHMARK_FILES)
    return (
        *scenarios,
        AstBenchmarkScenario.load(directory / BENCHMARK_FILES[-1], severity="go_around_boundary"),
    )


def glide_agl_ft(along_m: float) -> float:
    return max(0.0, TOUCHDOWN_AIM_M - along_m) * GLIDE_SLOPE / FT_TO_M


def _runway_26(runway_08: RunwayGeometry) -> RunwayGeometry:
    return runway_08.model_copy(
        update={
            "runway_id": "26",
            "threshold_lat_deg": runway_08.far_end_lat_deg,
            "threshold_lon_deg": runway_08.far_end_lon_deg,
            "far_end_lat_deg": runway_08.threshold_lat_deg,
            "far_end_lon_deg": runway_08.threshold_lon_deg,
            "magnetic_heading_deg": (runway_08.magnetic_heading_deg + 180) % 360,
        }
    )


# CYKF 26 geometry from the existing mission's reciprocal runway.
CYKF_26 = RunwayGeometry(
    runway_id="26",
    threshold_lat_deg=43.4660404,
    threshold_lon_deg=-80.3657561,
    far_end_lat_deg=43.4579304,
    far_end_lon_deg=-80.3897426,
    elevation_ft=1054,
    magnetic_heading_deg=254,
    width_m=45.72,
    source_key="xplane_navdata",
)


class CoupledC172PreSimPlant:
    """Runway-frame position and attitude with air-relative force integration.

    Forces use a lift/drag polar and a thrust curve. Pitch, roll and yaw use
    separate moment models. The runway imposes a vertical contact constraint.
    """

    mass_kg = 1080.0
    wing_area_m2 = 16.2
    density_kg_m3 = 1.18
    roll_time_constant_s = 0.14
    roll_rate_gain_deg_s = 40.11

    def __init__(
        self,
        scenario: AstBenchmarkScenario,
        *,
        seed: int,
        dt_s: float = 0.10,
        runway: RunwayGeometry = CYKF_26,
    ) -> None:
        self.dt_s = finite_number(dt_s, "dt_s")
        if self.dt_s not in (0.02, 0.10) or type(seed) is not int or seed < 0:
            raise ValueError("Use a 0.02 s or 0.10 s timestep and a nonnegative integer seed")
        self.scenario, self.runway = scenario, runway
        self._bearing_deg = runway.true_heading_deg
        self._bearing = math.radians(self._bearing_deg)
        self._gust_phase = tuple(np.random.default_rng(seed).uniform(0, 2 * np.pi, size=2))
        self.sequence = 0
        self.along_m, self.cross_m = scenario.initial_along_m, scenario.initial_cross_m
        self.agl_m = (
            0.0
            if scenario.is_takeoff
            else (glide_agl_ft(self.along_m) + scenario.initial_glide_offset_ft) * FT_TO_M
        )
        self.on_ground = scenario.is_takeoff
        self.throttle, self.flaps = scenario.initial_throttle, scenario.flap_ratio
        self.trim = 0.0
        self.pitch_rate = self.roll_rate = self.yaw_rate = self.bank = 0.0
        self.wind_along, self.wind_left, self.wind_up = self._wind()
        ias = scenario.initial_ias_kt * KT_TO_MPS
        self.vertical_mps = 0.0 if self.on_ground else -ias * GLIDE_SLOPE
        if self.on_ground:
            self.along_mps = self.left_mps = self.heading = self.pitch = 0.0
        else:
            horizontal = math.sqrt(ias**2 - self.vertical_mps**2)
            self.heading = math.degrees(math.asin(clip(self.wind_left / horizontal, 0.99)))
            self.along_mps = horizontal * math.cos(math.radians(self.heading)) + self.wind_along
            self.left_mps = 0.0
            qbar_s = self._dynamic_pressure_area(ias)
            alpha = (self.mass_kg * G / qbar_s - 0.39 - 0.23 * self.flaps) / 5.3
            self.pitch = math.degrees(alpha + math.atan2(self.vertical_mps, horizontal))
        self.touchdown: tuple[float, float] | None = None

    @property
    def time_s(self) -> float:
        return self.sequence * self.dt_s

    def _wind(self) -> tuple[float, float, float]:
        cfg = self.scenario.active_wind
        height = self.agl_m / FT_TO_M
        shear = (
            1.0
            if cfg.gust_below_agl_ft is None
            else min(1.0, max(0.0, (cfg.gust_below_agl_ft - height) / 18.0))
        )
        first, second = self._gust_phase
        gust = (
            cfg.gust_kt
            * shear
            * (
                0.55
                + 0.30 * math.sin(2 * math.pi * 0.12 * self.time_s + first)
                + 0.15 * math.sin(2 * math.pi * 0.41 * self.time_s + second)
            )
        )
        angle = math.radians(cfg.direction_relative_deg)
        steady = cfg.speed_kt * (cfg.aloft_wind_fraction + (1 - cfg.aloft_wind_fraction) * shear)
        speed = (steady + gust) * KT_TO_MPS
        # Oblique tailwind shear produces downdrafts in the low-altitude layer.
        up = KT_TO_MPS * cfg.gust_kt * shear * min(0.0, math.cos(angle)) * 0.55
        return -speed * math.cos(angle), speed * math.sin(angle), up

    def _air_motion(self) -> tuple[float, float, float, float]:
        forward = self.along_mps - self.wind_along
        left = self.left_mps - self.wind_left
        horizontal = math.hypot(forward, left)
        air_vertical = self.vertical_mps - self.wind_up
        speed = math.hypot(horizontal, air_vertical)
        course = math.atan2(-left, forward)
        gamma = math.atan2(self.vertical_mps, horizontal)
        beta = (math.degrees(course) - self.heading + 180) % 360 - 180
        return speed, course, gamma, beta

    @classmethod
    def _dynamic_pressure_area(cls, speed: float) -> float:
        return 0.5 * cls.density_kg_m3 * speed**2 * cls.wing_area_m2

    def _indicated_airspeed_kt(self, speed: float, beta: float) -> float:
        if self.on_ground:
            speed *= max(0.0, math.cos(math.radians(beta)))
        return speed / KT_TO_MPS

    def snapshot(self) -> AircraftStateSnapshot:
        speed, _, _, beta = self._air_motion()
        # Track and local velocity use the same earth-axis convention as AST live.
        track = math.degrees(math.atan2(-self.left_mps, self.along_mps))
        sin_h, cos_h = math.sin(self._bearing), math.cos(self._bearing)
        east = self.along_mps * sin_h - self.left_mps * cos_h
        south = -self.along_mps * cos_h - self.left_mps * sin_h
        lat, lon = self.runway.from_runway_frame(self.along_m, self.cross_m)
        agl = self.agl_m / FT_TO_M
        return AircraftStateSnapshot(
            timestamp=EPOCH + timedelta(seconds=self.time_s),
            sequence=self.sequence,
            simulator_time_s=self.time_s,
            aircraft_id=C172_STEAM_ID,
            source="fixture",
            signals={
                "simulation_fidelity": FIDELITY,
                "simulator.time_s": self.time_s,
                "position.latitude_deg": lat,
                "position.longitude_deg": lon,
                "altitude.agl_ft": agl,
                "altitude.msl_ft": self.runway.elevation_ft + agl,
                "attitude.pitch_deg": self.pitch,
                "attitude.roll_deg": self.bank,
                "rates.pitch_deg_s": self.pitch_rate,
                "rates.roll_deg_s": self.roll_rate,
                "rates.yaw_deg_s": self.yaw_rate,
                "navigation.heading_deg": (self.runway.magnetic_heading_deg + self.heading) % 360,
                "navigation.heading_true_deg": (self._bearing_deg + self.heading) % 360,
                "navigation.track_true_deg": (self._bearing_deg + track) % 360,
                "airspeed.indicated_kt": self._indicated_airspeed_kt(speed, beta),
                "airspeed.true_kt": speed / KT_TO_MPS,
                "aero.sideslip_deg": beta,
                "airframe.on_ground": self.on_ground,
                "ground.speed_mps": math.hypot(self.along_mps, self.left_mps),
                "vertical_speed.fpm": self.vertical_mps * 60 / FT_TO_M,
                "velocity.local_x_mps": east,
                "velocity.local_z_mps": south,
                "engine.running": True,
                "engine.throttle_ratio": self.throttle,
                "controls.elevator_trim_ratio": self.trim,
                "wing.flap_ratio": self.flaps,
                "controls.parking_brake_ratio": 0.0,
                "automation.autopilot_engaged": False,
            },
        )

    def step(
        self, output: ControlOutput, *, trim_delta: float = 0.0, flap_ratio: float | None = None
    ) -> AircraftStateSnapshot:
        self._advance(output, trim_delta=trim_delta, flap_ratio=flap_ratio)
        return self.snapshot()

    def _advance(
        self, output: ControlOutput, *, trim_delta: float = 0.0, flap_ratio: float | None = None
    ) -> None:
        pitch, roll, yaw, throttle = (
            finite_number(value, axis)
            for axis, value in zip(
                AXES, (output.pitch, output.roll, output.yaw, output.throttle), strict=True
            )
        )
        trim_delta = finite_number(trim_delta, "trim delta")
        flaps = self.flaps if flap_ratio is None else finite_number(flap_ratio, "flaps")
        if max(abs(pitch), abs(roll), abs(yaw), abs(trim_delta)) > 1 or not (
            0 <= throttle <= 1 and 0 <= flaps <= 1
        ):
            raise ValueError("Controls and configuration must be within their physical ranges")
        self.throttle, self.flaps = throttle, flaps
        self.trim = clip(self.trim + trim_delta, 1.0)
        speed, course, gamma, beta = self._air_motion()
        power = throttle * max(800.0, 2375.0 - 20.0 * speed)
        power += 520 * throttle**5  # Full-power propeller thrust reserve.
        alpha = math.radians(self.pitch) - gamma
        ground_effect = math.exp(-self.agl_m / 3.5)
        cl = clip(0.39 + 0.23 * flaps + 5.3 * alpha + 0.09 * pitch, 1.65)
        area_pressure = self._dynamic_pressure_area(speed)
        lift = area_pressure * cl * (1 + 0.16 * ground_effect)
        cd = 0.039 + 0.048 * flaps + 0.066 * cl**2 * (1 - 0.48 * ground_effect)
        drag = area_pressure * cd
        dt = self.dt_s
        old_height, old_along = self.agl_m, self.along_m
        self._attitude(pitch, roll, yaw, speed, beta, lift, gamma)
        if self.on_ground:
            ground_speed = math.hypot(self.along_mps, self.left_mps)
            traction = power - drag - 0.023 * max(0.0, self.mass_kg * G - lift)
            new_speed = max(0.0, ground_speed + traction * dt / self.mass_kg)
            heading = math.radians(self.heading)
            self.along_mps = new_speed * math.cos(heading)
            self.left_mps = -new_speed * math.sin(heading)
            if lift * math.cos(math.radians(self.bank)) > self.mass_kg * G and self.pitch > 4.0:
                self.on_ground = False
        if not self.on_ground:
            bank = math.radians(self.bank)
            relative_speed_accel = (power * math.cos(alpha) - drag) / self.mass_kg
            normal_accel = (lift * math.cos(bank) + power * math.sin(alpha)) / self.mass_kg
            side_force = lift * math.sin(bank) - area_pressure * (
                0.16 * math.radians(beta) + 0.06 * yaw
            )
            accel_planar = relative_speed_accel * math.cos(gamma) - normal_accel * math.sin(gamma)
            self.along_mps += dt * (
                accel_planar * math.cos(course) - side_force * math.sin(course) / self.mass_kg
            )
            self.left_mps -= dt * (
                accel_planar * math.sin(course) + side_force * math.cos(course) / self.mass_kg
            )
            self.vertical_mps += dt * (
                relative_speed_accel * math.sin(gamma) + normal_accel * math.cos(gamma) - G
            )
            self.agl_m += dt * self.vertical_mps
        self.along_m += dt * self.along_mps
        self.cross_m += dt * self.left_mps
        if not self.on_ground and self.agl_m <= 0 and self.vertical_mps < 0:
            fraction = old_height / (old_height - self.agl_m)
            self.touchdown = (
                old_along + fraction * (self.along_m - old_along),
                -self.vertical_mps * 60 / FT_TO_M,
            )
            self.agl_m, self.vertical_mps, self.on_ground = 0.0, 0.0, True
        self.sequence += 1
        self.wind_along, self.wind_left, self.wind_up = self._wind()

    def _attitude(
        self,
        elevator: float,
        aileron: float,
        rudder: float,
        speed: float,
        beta: float,
        lift: float,
        gamma: float,
    ) -> None:
        dt = self.dt_s
        if self.on_ground:
            ground_speed = math.hypot(self.along_mps, self.left_mps)
            ground_fraction = min(1.0, ground_speed / (55 * KT_TO_MPS))
            pitch_target = (20 + 24 * ground_fraction**2) * elevator
            pitch_target = max(-1.5, min(12.5, pitch_target))
            rotation_fraction = min(1.0, speed / (55 * KT_TO_MPS))
            p_factor = self.throttle * (0.37 - 0.25 * rotation_fraction)
            wind_vane = (
                self.wind_left
                / KT_TO_MPS
                * (
                    (0.087 + 0.050 * min(1.0, ground_speed / 12.0))
                    * (1 - 0.53 * rotation_fraction**2)
                )
            )
            yaw_target = 11.0 * (rudder - p_factor + wind_vane) * min(1.0, ground_speed / 8)
            self.yaw_rate += -math.expm1(-dt / 0.18) * (yaw_target - self.yaw_rate)
            roll_target = 0.8 * aileron + 0.003 * beta
            self.roll_rate = 7.0 * (roll_target - self.bank)
        else:
            pitch_target = (
                0.8
                + 5.2 * self.throttle
                - 2.0 * self.flaps
                + PITCH_GAIN_DEG_PER_RATIO * elevator
                + 13.0 * self.trim
                + 0.12 * math.degrees(gamma)
            )
            turn_rate = math.degrees(
                lift * math.sin(math.radians(self.bank)) / (self.mass_kg * max(12.0, speed))
            )
            q_scale = min(1.8, (speed / (75 * KT_TO_MPS)) ** 2)
            yaw_target = turn_rate + q_scale * (
                2.7 * beta + 21.0 * rudder - 3.8 * aileron - 1.1 * self.throttle
            )
            self.yaw_rate += -math.expm1(-dt / 0.23) * (yaw_target - self.yaw_rate)
            roll_target = q_scale * (self.roll_rate_gain_deg_s * aileron + 0.42 * beta)
            self.roll_rate += -math.expm1(-dt / self.roll_time_constant_s) * (
                roll_target - self.roll_rate
            )
        wn = PITCH_NATURAL_FREQUENCY_RAD_S
        self.pitch_rate += dt * (
            wn**2 * (pitch_target - self.pitch) - 2 * PITCH_DAMPING_RATIO * wn * self.pitch_rate
        )
        self.pitch += dt * self.pitch_rate
        self.bank += dt * self.roll_rate
        self.heading = (self.heading + self.yaw_rate * dt + 180) % 360 - 180


class ControlSample(SPMContract):
    time_s: float
    on_ground: bool
    sideslip_deg: float
    pitch: float
    roll: float
    yaw: float
    throttle: float
    trim_step: float
    filtered_pitch_force_n: float | None = None


class AstTrialSample(ControlSample):
    along_m: float
    cross_m: float
    agl_ft: float
    ias_kt: float
    target_ias_kt: float
    altitude_error_ft: float | None
    vertical_speed_fpm: float
    bank_deg: float
    pitch_attitude_deg: float
    heading_relative_deg: float
    throttle_step: float
    tactical_mode: TacticalControlMode | None
    tactical_reason: str | None
    go_around_triggered: bool


class ControlTextureMetrics(SPMContract):
    psd_high_freq_ratio: dict[str, float]
    dwell_median_s: dict[str, float]
    max_abs_sideslip_deg: float | None
    ari_cross_correlation: float
    ari_lag_s: float
    trim_step_count: int
    mean_abs_pitch_force_n: float | None
    sideslip_rms_deg: float | None
    control_zero_crossing_rate_hz: dict[str, float]
    control_dwell_durations_s: dict[str, tuple[float, ...]]
    control_psd_band_power: dict[str, dict[str, float]]


class AstTrialMetrics(ControlTextureMetrics):
    cross_track_rmse_m: float
    max_abs_cross_track_m: float
    airspeed_rmse_kt: float
    glidepath_altitude_rmse_ft: float | None
    max_abs_bank_deg: float
    touchdown_along_m: float | None
    touchdown_sink_fpm: float | None
    go_around_triggered: bool
    go_around_trigger_agl_ft: float | None
    throttle_discrete_step_count: int
    tactical_modes: tuple[TacticalControlMode, ...]
    final_agl_ft: float
    final_vertical_speed_fpm: float
    final_cross_m: float
    final_airspeed_error_kt: float
    outcome: Outcome


class AstTrial(SPMContract):
    simulation_fidelity: Literal["offline_coupled_6dof_presim"] = FIDELITY
    scenario_id: ScenarioId
    condition: str
    model: ModelId
    seed: int
    dt_s: float
    scenario_hash: str
    controller_hash: str
    metrics: AstTrialMetrics
    samples: tuple[AstTrialSample, ...]
    terminal_state: AstTrialSample
    termination_detail: str | None = None


def wasserstein_1d(
    u: Sequence[float] | NDArray[np.number], v: Sequence[float] | NDArray[np.number]
) -> float:
    """Integrate the absolute difference between two uniformly weighted empirical CDFs."""
    distributions = []
    for values in (u, v):
        array = np.asarray(values)
        if (
            array.ndim != 1
            or array.size == 0
            or array.dtype.kind not in "iuf"
            or not np.all(np.isfinite(array))
            or any(isinstance(item, (bool, np.bool_)) for item in values)
        ):
            raise ValueError("Wasserstein samples must be nonempty finite real vectors")
        distributions.append(np.sort(array.astype(np.float64)))
    left, right = distributions
    grid = np.unique(np.concatenate((left, right)))
    cdf_left = np.searchsorted(left, grid[:-1], side="right") / left.size
    cdf_right = np.searchsorted(right, grid[:-1], side="right") / right.size
    gap = np.abs(cdf_left - cdf_right)
    with np.errstate(over="ignore"):
        distance = float(np.sum(grid[1:] * gap - grid[:-1] * gap))
    if not math.isfinite(distance):
        raise ValueError("Wasserstein distance exceeds floating point range")
    return distance


def control_texture_metrics(
    samples: Sequence[ControlSample], dt_s: float, *, terminal: ControlSample | None = None
) -> ControlTextureMetrics:
    """Uniform commands; positive ARI lag means rudder follows aileron.

    Steady force uses the last fifth of airborne commands with force telemetry.
    Dwell is a consecutive sub-0.002 ratio/s hold.
    """
    dt = finite_number(dt_s, "dt_s")
    if dt <= 0 or not samples:
        raise ValueError("Texture requires command samples and a positive timestep")
    high_freq: dict[str, float] = {}
    reversal_rates: dict[str, float] = {}
    dwells: dict[str, tuple[float, ...]] = {}
    bands: dict[str, dict[str, float]] = {}
    for axis in AXES:
        signal = np.array([getattr(sample, axis) for sample in samples])
        velocity = np.diff(signal) / dt
        stationary = np.abs(velocity) < 0.002
        signs = np.sign(velocity[~stationary])
        reversal_rates[axis] = float(np.count_nonzero(np.diff(signs))) / max(dt, dt * velocity.size)
        edges = np.flatnonzero(np.diff(np.r_[False, stationary, False]))
        dwells[axis] = tuple(float(length) * dt for length in edges[1::2] - edges[::2])
        # One-sided rectangular periodogram, integrated in ratio squared. DC is removed.
        frequency = np.fft.rfftfreq(signal.size, dt)
        # Remove the first level before centering so a constant lever has exactly zero AC power.
        variation = signal - signal[0]
        power = (np.abs(np.fft.rfft(variation - np.mean(variation))) / signal.size) ** 2
        power[1 : (signal.size + 1) // 2] *= 2
        total = float(power[1:].sum())
        high_freq[axis] = min(1.0, float(power[frequency > 1].sum()) / total) if total else 0.0
        bands[axis] = {
            "<0.3 Hz": float(power[frequency < 0.3].sum()),
            "0.3–1.2 Hz": float(power[(frequency >= 0.3) & (frequency < 1.2)].sum()),
            "1.2–3.0 Hz": float(power[(frequency >= 1.2) & (frequency <= 3)].sum()),
            ">3.0 Hz": float(power[frequency > 3].sum()),
        }
    roll = np.array([s.roll for s in samples])
    yaw = np.array([s.yaw for s in samples])
    roll -= roll[0]
    yaw -= yaw[0]
    roll -= roll.mean()
    yaw -= yaw.mean()
    norm = np.linalg.norm(roll) * np.linalg.norm(yaw)
    peak = lag = 0.0
    if norm > np.finfo(float).eps:
        # Zero-padded linear correlation, normalized by whole-series energy.
        n = len(samples)
        size = 1 << (2 * n - 1).bit_length()
        corr = np.fft.irfft(np.fft.rfft(yaw, size) * np.fft.rfft(roll, size).conj(), size)
        lags = np.arange(1 - n, n)
        values = corr[lags % size] / norm
        index = int(np.argmax(abs(values)))
        peak, lag = float(np.clip(values[index], -1, 1)), float(lags[index]) * dt
    airborne = [s for s in samples if not s.on_ground]
    slip = [s.sideslip_deg for s in airborne]
    if terminal is not None and not terminal.on_ground:
        slip.append(terminal.sideslip_deg)
    forces = [
        abs(s.filtered_pitch_force_n)
        for s in airborne[len(airborne) * 4 // 5 :]
        if s.filtered_pitch_force_n is not None
    ]
    return ControlTextureMetrics(
        psd_high_freq_ratio=high_freq,
        dwell_median_s={k: float(np.median(v)) if v else 0.0 for k, v in dwells.items()},
        control_zero_crossing_rate_hz=reversal_rates,
        control_dwell_durations_s=dwells,
        control_psd_band_power=bands,
        ari_cross_correlation=peak,
        ari_lag_s=lag,
        sideslip_rms_deg=_rmse(slip) if slip else None,
        max_abs_sideslip_deg=max(map(abs, slip), default=None),
        trim_step_count=sum(s.trim_step != 0 for s in samples),
        mean_abs_pitch_force_n=float(np.mean(forces)) if forces else None,
    )


def _rmse(values: Sequence[float]) -> float:
    return math.sqrt(math.fsum(value**2 for value in values) / len(values))


def compute_trial_metrics(
    samples: Sequence[AstTrialSample],
    *,
    dt_s: float,
    terminal_state: AstTrialSample,
    outcome: Outcome,
    touchdown: tuple[float, float] | None,
) -> AstTrialMetrics:
    dt = finite_number(dt_s, "dt_s")
    if dt <= 0 or not samples:
        raise ValueError("Trial metrics require samples and a positive timestep")
    texture = control_texture_metrics(samples, dt, terminal=terminal_state)
    states = (*samples, terminal_state)
    trigger = next((sample.agl_ft for sample in samples if sample.go_around_triggered), None)
    glide_errors = [
        sample.altitude_error_ft for sample in states if sample.altitude_error_ft is not None
    ]
    return AstTrialMetrics(
        cross_track_rmse_m=_rmse([sample.cross_m for sample in states]),
        max_abs_cross_track_m=max(abs(sample.cross_m) for sample in states),
        airspeed_rmse_kt=_rmse([sample.ias_kt - sample.target_ias_kt for sample in states]),
        glidepath_altitude_rmse_ft=_rmse(glide_errors) if glide_errors else None,
        **texture.model_dump(),
        max_abs_bank_deg=max(abs(sample.bank_deg) for sample in states),
        touchdown_along_m=None if touchdown is None else touchdown[0],
        touchdown_sink_fpm=None if touchdown is None else touchdown[1],
        go_around_triggered=trigger is not None,
        go_around_trigger_agl_ft=trigger,
        throttle_discrete_step_count=sum(sample.throttle_step != 0 for sample in samples),
        tactical_modes=tuple(
            dict.fromkeys(
                sample.tactical_mode for sample in samples if sample.tactical_mode is not None
            )
        ),
        final_agl_ft=terminal_state.agl_ft,
        final_vertical_speed_fpm=terminal_state.vertical_speed_fpm,
        final_cross_m=terminal_state.cross_m,
        final_airspeed_error_kt=terminal_state.ias_kt - terminal_state.target_ias_kt,
        outcome=outcome,
    )


def _pilot_config(root: Path, model: ModelId, seed: int) -> FourAxisSPMConfig:
    novice = model == "M4_DM_4Axis_Novice"
    vanilla = model == "M1_Vanilla_Hess"
    proficiency: Proficiency = "Novice" if novice else "Skilled"
    pitch_base = benchmark_pitch_parameters(root)
    roll = HessRollManifest.load(
        root / "configs/control_models/hess_roll/c172-bank-identified.yaml"
    )
    cfg = TacticalSchedulerConfig.novice() if novice else TacticalSchedulerConfig.skilled()
    preview = 0.0 if vanilla else 0.25 if novice else 1.0

    def parameters(base: HessParameters, channel_seed: int) -> HessParameters:
        profile = base if vanilla else proficiency_parameters(base, proficiency)
        return profile.model_copy(update={"remnant_seed": channel_seed})

    pitch = parameters(pitch_base, seed * 3)
    roll_params = parameters(roll.parameters, seed * 3 + 1)
    yaw = parameters(pitch_base, seed * 3 + 2)
    channel_deadbands = (
        pitch.perceptual_error_deadband_deg,
        roll_params.perceptual_error_deadband_deg,
        1.2 if novice else 0.35,
        0.25,
    )
    fine_throttle = model == "M2_PISPM_NoScheduler" or model in SKILLED_MODELS
    energy = PulsedEnergyInceptorConfig(
        refractory_s=4.0 if novice else 2.0,
        energy_trigger_ft=25.0 if novice else 10.0,
        energy_gain_per_ft=0.0 if vanilla else 0.00070,
        airspeed_gain_per_kt=0.0 if vanilla else 0.006,
        minimum_quantum=0.03,
        approach_fine_step_size=0.02 if fine_throttle else None,
        approach_minimum_throttle=0.30 if fine_throttle else 0.20,
        trim_threshold_n=1000.0 if vanilla else 1.0,
    )
    return FourAxisSPMConfig(
        pitch_parameters=pitch,
        pitch_mapping=HessPitchMapping(
            pitch_gain_ratio_per_n=PITCH_MAPPING_RATIO_PER_N,
            pitch_sign=1,
            pitch_rate_limit_per_s=0.35,
        ),
        roll_manifest=roll.model_copy(
            update={
                "parameters": roll_params,
                "execution": roll.execution.model_copy(update={"maximum_sideslip_deg": 15.0}),
            }
        ),
        yaw_config=HessYawConfig(
            parameters=yaw,
            mapping=HessYawMapping(gain_ratio_per_n=0.10, sign=1),
            output_rate_per_s=0.65,
            output_limit=0.85,
            preview_authority=preview,
            ground_transition_agl_ft=8.0,
        ),
        energy_config=energy,
        perceptual_gate=PerceptualGateConfig(
            enabled=not vanilla,
            channels={
                channel: PerceptualChannelConfig(
                    deadband=0.0 if vanilla else deadband,
                    base_scan_interval_s=cfg.base_scan_s,
                    **({"extrapolation_weight": 0.0} if model == "M3_Hold_Only" else {}),
                )
                for channel, deadband in zip(CHANNELS, channel_deadbands, strict=True)
            },
        ),
        pitch_preview_gain=0.35 * preview,
        rotation_preview_pitch_deg=2.0 * preview,
        flare_preview_pitch_deg=4.5 * preview,
        flare_rate_preview_s=0.35 if model in SKILLED_MODELS else None,
        turn_lift_gain_deg_per_g=5.345 * preview,
        roll_preview_gain_s=0.25 * preview,
    )


class BenchmarkController:
    """Fresh state for one model/trial, shared by the surrogate and desktop runner."""

    def __init__(
        self,
        model: ModelId,
        pid: ClosedLoopMissionController,
        pilot: FourAxisPilotController | None,
        scheduler: TacticalModeAndAttentionScheduler | None,
    ) -> None:
        self.model, self.pid, self.pilot, self.scheduler = model, pid, pilot, scheduler
        self._last_pid_command: ControlOutput | None = None

    @property
    def configuration_hash(self) -> str:
        payload = {
            "model": self.model,
            "mission": self.pid.config.model_dump(mode="json"),
            "pilot": self.pilot.config.configuration_hash if self.pilot else None,
            "scheduler": self.scheduler.config.configuration_hash if self.scheduler else None,
        }
        if self.model == "M0_PID":
            payload["approach_output_limits"] = PID_APPROACH_LIMITS
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def schedule(
        self, guidance: MissionGuidance, snapshot: AircraftStateSnapshot, dt_s: float, wind: float
    ) -> FourAxisScheduleOverride | TacticalScheduleDirective:
        if self.scheduler is None or self.pilot is None:
            return FourAxisScheduleOverride(crosswind_from_right_kt=wind)
        return self.scheduler.step(
            guidance,
            snapshot,
            dt_s,
            channel_uncertainties=self.pilot.channel_uncertainties,
            crosswind_from_right_kt=wind,
        )

    def step(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        *,
        schedule: FourAxisScheduleOverride | TacticalScheduleDirective,
        lateral_intent: LateralIntent | None = None,
    ) -> ControlOutput:
        if self.pilot is None:
            command = self.pid.compute(
                guidance, snapshot, dt_s, pitch_reference_deg=guidance.target_pitch_deg
            )
            if guidance.phase in (MissionPhaseState.APPROACH, MissionPhaseState.FLARE):
                bounded = {}
                for axis, (limit, slew) in PID_APPROACH_LIMITS.items():
                    demand = finite_number(getattr(command, axis), axis)
                    previous = 0.0
                    if self._last_pid_command is not None:
                        previous = finite_number(getattr(self._last_pid_command, axis), axis)
                    elif axis == "throttle":
                        previous = finite_number(snapshot.signals["engine.throttle_ratio"], axis)
                    lower = 0.0 if axis == "throttle" else -limit
                    bounded[axis] = max(
                        lower, min(limit, previous + clip(demand - previous, slew * dt_s))
                    )
                command = command.model_copy(update=bounded)
                # Keep the attitude PIDs' rate limiters anchored to the applied demand.
                self.pid.pitch.previous_output = bounded["pitch"]
                self.pid.roll.previous_output = bounded["roll"]
            self._last_pid_command = command
            return command
        output = self.pilot.step(
            guidance, snapshot, dt_s, schedule=schedule, lateral_intent=lateral_intent
        )
        if self.model == "M1_Vanilla_Hess" and guidance.phase is MissionPhaseState.APPROACH:
            ias = finite_number(snapshot.signals["airspeed.indicated_kt"], "IAS")
            effort = self.pid.throttle.update(guidance.target_airspeed_kt - ias, dt_s)
            return output.model_copy(
                update={"throttle": max(0.0, min(1.0, guidance.target_throttle + effort))}
            )
        return output


def build_benchmark_controller(
    root: Path,
    model: ModelId,
    *,
    seed: int = SEEDS[0],
    mission: FullMissionConfig | None = None,
    runway: RunwayGeometry | None = None,
) -> BenchmarkController:
    if model not in ABLATION_MODELS:
        raise ValueError(f"Unsupported ablation model: {model}")
    if mission is None:
        mission = FullMissionConfig.load(
            root / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml"
        )
    if runway is None:
        runway = _runway_26(mission.runway)
    pid = ClosedLoopMissionController(mission)
    pilot = None if model == "M0_PID" else FourAxisPilotController(_pilot_config(root, model, seed))
    scheduler = None
    if model in SKILLED_MODELS or model == "M4_DM_4Axis_Novice":
        cfg = (
            TacticalSchedulerConfig.skilled()
            if model in SKILLED_MODELS
            else (TacticalSchedulerConfig.novice())
        )
        scheduler = TacticalModeAndAttentionScheduler(
            cfg.model_copy(
                update={
                    "go_around_gate_agl_ft": 350.0,
                    "flare_commit_agl_ft": 15.0 if model in SKILLED_MODELS else None,
                    "dynamic_scan_intervals": model != "M3_Fixed_DeltaT",
                    "instability_confirm_s": mission.targets.approach_instability_hold_s,
                    "max_approach_cross_track_m": 30.0,
                    "max_approach_sink_fpm": 500.0,
                    "max_approach_speed_error_kt": 8.0,
                }
            ),
            runway,
        )
    return BenchmarkController(model, pid, pilot, scheduler)


def _trial_guidance(
    plant: CoupledC172PreSimPlant,
    sample: AstTrialSample,
    mission: FullMissionConfig,
    rotation_started: bool,
    go_around: bool,
) -> MissionGuidance:
    scenario = plant.scenario
    cross, agl = sample.cross_m, sample.agl_ft
    target_altitude = None
    target_speed = scenario.target_ias_kt
    heading = plant.runway.magnetic_heading_deg
    if scenario.is_takeoff:
        assert scenario.rotation_speed_kt is not None
        if plant.on_ground:
            phase = MissionPhaseState.ROTATE if rotation_started else MissionPhaseState.TAKEOFF_ROLL
            track_error = math.degrees(math.atan2(plant.left_mps, max(0.01, plant.along_mps)))
            heading += clip(0.65 * cross + 0.6 * track_error, 6.0) - 0.8 * plant.yaw_rate
            target_speed = scenario.rotation_speed_kt
            pitch = mission.targets.rotation_pitch_deg if rotation_started else 0.0
            bank = clip(0.8 * scenario.active_wind.nominal_right_crosswind_kt, 5.0)
        else:
            phase = MissionPhaseState.ROTATE if agl < 20 else MissionPhaseState.INITIAL_CLIMB
            acceleration = 0.10 * cross + 0.64 * plant.left_mps
            bank = clip(math.degrees(math.atan2(acceleration, G)), 12.0)
            pitch = mission.targets.rotation_pitch_deg
        throttle = 1.0
    elif go_around:
        phase = MissionPhaseState.GO_AROUND
        pitch, bank, throttle, target_speed = 7.5, 0.0, 1.0, 75.0
    else:
        phase = MissionPhaseState.APPROACH
        if agl <= 28 and scenario.condition != "2A":
            phase = MissionPhaseState.FLARE

        throttle = scenario.initial_throttle
        target_altitude = plant.runway.elevation_ft + glide_agl_ft(sample.along_m)
        assert sample.altitude_error_ft is not None
        nominal_sink = -math.hypot(plant.along_mps, plant.left_mps) * 60 * GLIDE_SLOPE / FT_TO_M
        target_sink = nominal_sink + clip(-1.65 * sample.altitude_error_ft, 240.0)
        pitch = clip(1.0 + 0.008 * (target_sink - sample.vertical_speed_fpm), 7.0)
        if phase is MissionPhaseState.FLARE:
            pitch = clip(4.2 + 0.014 * (-100 - sample.vertical_speed_fpm), 9.5)
        target_left = clip(-0.10 * cross, 5.0)
        bank = clip(math.degrees(math.atan2(0.72 * (plant.left_mps - target_left), G)), 10.0)
    return MissionGuidance(
        phase=phase,
        target_heading_deg=heading % 360,
        target_airspeed_kt=target_speed,
        target_altitude_ft=target_altitude,
        target_pitch_deg=pitch,
        target_roll_deg=bank,
        target_throttle=throttle,
        source_rule_id=scenario.scenario_id,
    )


def _sample(
    plant: CoupledC172PreSimPlant,
    target_ias: float,
    *,
    go_around: bool,
) -> AstTrialSample:
    speed, _, _, beta = plant._air_motion()
    agl = plant.agl_m / FT_TO_M
    return AstTrialSample(
        time_s=plant.time_s,
        along_m=plant.along_m,
        cross_m=plant.cross_m,
        agl_ft=agl,
        ias_kt=plant._indicated_airspeed_kt(speed, beta),
        target_ias_kt=target_ias,
        altitude_error_ft=(
            None if plant.scenario.is_takeoff or go_around else agl - glide_agl_ft(plant.along_m)
        ),
        vertical_speed_fpm=plant.vertical_mps * 60 / FT_TO_M,
        sideslip_deg=beta,
        bank_deg=plant.bank,
        pitch_attitude_deg=plant.pitch,
        heading_relative_deg=plant.heading,
        on_ground=plant.on_ground,
        pitch=0.0,
        roll=0.0,
        yaw=0.0,
        throttle=plant.throttle,
        throttle_step=0.0,
        trim_step=0.0,
        tactical_mode=None,
        tactical_reason=None,
        go_around_triggered=False,
    )


def run_trial(
    root: Path,
    scenario: AstBenchmarkScenario,
    model: ModelId,
    *,
    seed: int,
    dt_s: float = 0.10,
) -> AstTrial:
    mission = FullMissionConfig.load(
        root / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml"
    )
    runway = _runway_26(mission.runway)
    plant = CoupledC172PreSimPlant(scenario, seed=seed, dt_s=dt_s, runway=runway)
    controller = build_benchmark_controller(root, model, seed=seed, mission=mission, runway=runway)
    samples: list[AstTrialSample] = []
    rotation_started = False
    trigger_height = None
    reacquired_s = 0.0
    outcome: Outcome = "time_limit"
    termination_detail = None
    reference_speed = scenario.target_ias_kt
    # The ground preview cue saturates at 15 kt. The plant receives the full wind.
    wind = clip(scenario.active_wind.nominal_right_crosswind_kt, 15.0)
    runway_length = runway.length_m
    for _ in range(math.ceil((scenario.duration_s + scenario.terminal_extension_s) / dt_s)):
        snapshot = plant.snapshot()
        state = _sample(plant, reference_speed, go_around=trigger_height is not None)
        if scenario.rotation_speed_kt is not None:
            rotation_started |= state.ias_kt >= scenario.rotation_speed_kt
        guidance = _trial_guidance(
            plant, state, mission, rotation_started, trigger_height is not None
        )
        schedule = controller.schedule(guidance, snapshot, dt_s, wind if plant.on_ground else 0.0)
        directive = schedule if isinstance(schedule, TacticalScheduleDirective) else None
        try:
            output = controller.step(
                guidance,
                snapshot,
                dt_s,
                schedule=schedule,
                lateral_intent=LateralIntent(mode="bank_hold", bank_deg=guidance.target_roll_deg),
            )
        except ValueError as error:
            if "envelope exceeded" not in str(error).lower() or not samples:
                raise
            outcome = "controller_envelope_exceeded"
            termination_detail = str(error)
            break
        energy = output.metadata.get("dm_4axis_spm", {}).get("energy", {})
        trim_step = energy.get("recommended_trim_delta_ratio", 0.0)
        force = energy.get("filtered_pitch_force_n")
        throttle_step = (
            finite_number(output.throttle, "throttle") - plant.throttle
            if model in ABLATION_MODELS[:2]
            else energy["throttle_step_delta"]
        )

        triggered = directive is not None and directive.go_around_triggered
        if triggered:
            trigger_height = state.agl_ft
        reference_speed = (
            guidance.target_airspeed_kt
            if directive is None
            else directive.resolved_target_airspeed_kt
        )
        samples.append(
            state.model_copy(
                update={
                    "target_ias_kt": reference_speed,
                    "pitch": output.pitch,
                    "roll": output.roll,
                    "yaw": output.yaw,
                    "throttle": output.throttle,
                    "throttle_step": throttle_step,
                    "trim_step": trim_step,
                    "filtered_pitch_force_n": force,
                    "tactical_mode": None if directive is None else directive.mode,
                    "tactical_reason": None if directive is None else directive.reason,
                    "go_around_triggered": triggered,
                }
            )
        )
        plant._advance(
            output,
            trim_delta=trim_step,
            flap_ratio=None if directive is None else directive.recommended_flap_ratio,
        )
        agl = plant.agl_m / FT_TO_M
        sink = plant.vertical_mps * 60 / FT_TO_M
        ias = plant._air_motion()[0] / KT_TO_MPS
        if plant.touchdown is not None:
            along, touchdown_sink = plant.touchdown
            outcome = (
                "landed"
                if (
                    not scenario.is_takeoff
                    and trigger_height is None
                    and 0 <= along <= 650
                    and abs(plant.cross_m) <= 12
                    and touchdown_sink < 400
                )
                else "unqualified_touchdown"
            )
            break
        if (
            scenario.is_takeoff
            and plant.on_ground
            and (abs(plant.cross_m) > runway.width_m / 2 or plant.along_m > runway_length)
        ):
            outcome = "runway_excursion"
            break
        if trigger_height is not None and agl >= trigger_height + 150 and sink > 250 and ias >= 60:
            outcome = "go_around_complete"
            break
        if scenario.climb_target_msl_ft is not None and (
            agl + runway.elevation_ft >= scenario.climb_target_msl_ft and sink > 0
        ):
            outcome = "climb_complete"
            break
        if scenario.condition == "2A" and trigger_height is None:
            stable = (
                abs(plant.cross_m) <= 12
                and abs(ias - scenario.target_ias_kt) <= 6
                and abs(agl - glide_agl_ft(plant.along_m)) <= 55
            )
            reacquired_s = reacquired_s + dt_s if stable else 0.0
            if agl <= 250 and reacquired_s + 1e-10 >= 3.0:
                outcome = "approach_reacquired"
                break

    terminal_state = _sample(plant, reference_speed, go_around=trigger_height is not None)
    terminal_state = terminal_state.model_copy(
        update={axis: getattr(samples[-1], axis) for axis in AXES}
    )
    return AstTrial(
        scenario_id=scenario.scenario_id,
        condition=scenario.condition,
        model=model,
        seed=seed,
        dt_s=dt_s,
        scenario_hash=scenario.configuration_hash,
        controller_hash=controller.configuration_hash,
        samples=tuple(samples),
        terminal_state=terminal_state,
        termination_detail=termination_detail,
        metrics=compute_trial_metrics(
            samples,
            dt_s=dt_s,
            terminal_state=terminal_state,
            outcome=outcome,
            touchdown=plant.touchdown,
        ),
    )
