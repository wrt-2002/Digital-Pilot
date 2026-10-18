"""Explicit, independent contracts for experimental Hess lateral control."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import ConfigDict, Field, model_validator

from digital_pilot.control.hess_config import HessParameters
from digital_pilot.types import FrozenModel

LateralMode = Literal["wings_level", "bank_hold", "heading_hold", "path_follow"]


class RollContract(FrozenModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    @property
    def configuration_hash(self) -> str:
        return hashlib.sha256(
            json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()
        ).hexdigest()


class GeoPoint(RollContract):
    latitude_deg: float = Field(ge=-90, le=90)
    longitude_deg: float = Field(ge=-180, le=180)


class LateralIntent(RollContract):
    mode: LateralMode
    bank_deg: float | None = Field(default=None, ge=-30, le=30)
    heading_magnetic_deg: float | None = Field(default=None, ge=0, lt=360)
    leg_start: GeoPoint | None = None
    leg_end: GeoPoint | None = None

    @model_validator(mode="after")
    def required_target(self) -> LateralIntent:
        if self.mode == "bank_hold" and self.bank_deg is None:
            raise ValueError("bank_hold requires bank_deg")
        if self.mode == "heading_hold" and self.heading_magnetic_deg is None:
            raise ValueError("heading_hold requires magnetic heading")
        if self.mode == "path_follow" and (self.leg_start is None or self.leg_end is None):
            raise ValueError("path_follow requires a complete leg")
        return self


class LateralGuidanceConfig(RollContract):
    mode: LateralMode = "heading_hold"
    heading_gain_per_s: float = Field(default=0.12, gt=0, le=1)
    turn_rate_limit_deg_s: float = Field(default=3, gt=0, le=10)
    bank_limit_deg: float = Field(default=20, gt=0, lt=30)
    approach_bank_limit_deg: float = Field(default=10, gt=0, le=20)
    reference_tau_s: float = Field(default=0.5, gt=0, le=5)
    reference_rate_deg_s: float = Field(default=5, gt=0, le=20)
    minimum_tas_kt: float = Field(default=55, gt=0)
    minimum_groundspeed_mps: float = Field(default=5, gt=0)
    minimum_agl_ft: float = Field(default=300, ge=0)
    lookahead_time_s: float = Field(default=12, gt=0, le=60)
    minimum_lookahead_m: float = Field(default=100, gt=0)
    maximum_wind_angle_deg: float = Field(default=60, gt=0, le=75)


class HessRollMapping(RollContract):
    gain_ratio_per_n: float | None = Field(default=None, gt=0, le=10)
    sign: Literal[-1, 1] | None = None
    bias: float = Field(default=0, ge=-0.4, le=0.4)
    deadzone_n: float = Field(default=0, ge=0)

    @model_validator(mode="after")
    def calibration_pair(self) -> HessRollMapping:
        if (self.gain_ratio_per_n is None) != (self.sign is None):
            raise ValueError("Roll mapping requires gain and sign together")
        return self

    @property
    def calibrated(self) -> bool:
        return self.gain_ratio_per_n is not None and self.sign is not None


class RollExecutionConfig(RollContract):
    core_period_s: float = Field(default=0.02, gt=0, le=0.1)
    composition: Literal["shadow", "legacy", "direct", "blend"] = "shadow"
    blend_fraction: float = Field(default=0.15, gt=0, le=1)
    authority_ramp_s: float = Field(default=2, gt=0, le=30)
    output_limit: float = Field(default=0.4, gt=0, le=0.4)
    output_rate_per_s: float = Field(default=0.4, gt=0, le=1)
    output_acceleration_per_s2: float = Field(default=1, gt=0, le=5)
    maximum_roll_rate_deg_s: float = Field(default=30, gt=0, le=90)
    maximum_sideslip_deg: float = Field(default=10, gt=0, le=20)
    maximum_sample_gap_s: float = Field(default=0.3, gt=0, le=1)
    enabled_phases: tuple[str, ...] = ("CLIMB", "LEVEL_OFF", "CRUISE", "RETURN", "DESCENT")

    @model_validator(mode="after")
    def airborne_phases_only(self) -> RollExecutionConfig:
        allowed = {"INITIAL_CLIMB", "CLIMB", "LEVEL_OFF", "CRUISE", "RETURN", "DESCENT",
                   "APPROACH", "GO_AROUND"}
        if not self.enabled_phases or not set(self.enabled_phases) <= allowed:
            raise ValueError("Roll control phases must be supported airborne phases")
        if len(set(self.enabled_phases)) != len(self.enabled_phases):
            raise ValueError("Duplicate roll phases")
        return self


class RollCalibration(RollContract):
    calibration_id: str = Field(min_length=1)
    aircraft_id: str = Field(min_length=1)
    aircraft_package_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    controller_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_path: str = Field(min_length=1)
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    aircraft_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    minimum_tas_kt: float = Field(gt=0)
    maximum_tas_kt: float = Field(gt=0)
    simulator_only: Literal[True] = True

    @model_validator(mode="after")
    def speed_interval(self) -> RollCalibration:
        if self.maximum_tas_kt <= self.minimum_tas_kt:
            raise ValueError("Invalid calibration speed range")
        return self


class HessRollManifest(RollContract):
    control_model_id: Literal["hess_roll"] = "hess_roll"
    version: Literal["0.1.0-dev"] = "0.1.0-dev"
    validation_status: Literal["experimental_uncalibrated", "simulator_identified_local"] = (
        "experimental_uncalibrated"
    )
    parameters: HessParameters
    mapping: HessRollMapping = Field(default_factory=HessRollMapping)
    guidance: LateralGuidanceConfig = Field(default_factory=LateralGuidanceConfig)
    execution: RollExecutionConfig = Field(default_factory=RollExecutionConfig)

    @classmethod
    def load(cls, path: Path) -> HessRollManifest:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
