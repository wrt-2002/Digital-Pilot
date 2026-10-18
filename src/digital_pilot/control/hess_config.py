from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, field_validator, model_validator

from digital_pilot.types import FrozenModel


class HessParameters(FrozenModel):
    """Resolved parameters for one stateful Hess pitch-control instance.

    The numeric defaults and ranges originate in the MIT-licensed
    ``digital_pilot_platform`` Hess implementation. Values are engineering initialisations pending
    human-in-the-loop identification, not certified physiological constants.
    """

    controller_version: str
    profile_id: str
    profile_version: str
    skill_level: float = Field(ge=0.0, le=1.0)
    tau0_s: float = Field(ge=0.0, le=2.0)
    tau1_s: float = Field(ge=0.0, le=2.0)
    ke: float = Field(gt=0.0, le=100.0)
    kedot: float = Field(ge=0.0, le=100.0)
    sigma_mode: Literal["hard_switch", "logistic_blend"]
    sigma_threshold: float = Field(ge=0.0, le=10.0)
    sigma_beta: float = Field(gt=0.0, le=1000.0)
    k1: float = Field(ge=0.0, le=10.0)
    t1_s: float = Field(gt=0.0, le=10.0)
    k2_true: float = Field(gt=0.0, le=100.0)
    t2_true_s: float = Field(gt=0.0, le=10.0)
    alpha_m: float = Field(gt=0.0, le=2.0)
    delta_t2_s: float = Field(ge=-1.0, le=1.0)
    internal_model_k: int = Field(ge=1, le=6)
    neuromuscular_frequency_rad_s: float = Field(gt=0.0, le=100.0)
    neuromuscular_damping: float = Field(gt=0.0, le=5.0)
    remnant_rms_n: float = Field(ge=0.0, le=10.0)
    remnant_bandwidth_hz: float = Field(gt=0.0, le=50.0)
    remnant_seed: int
    error_rate_method: Literal[
        "backward_difference", "low_pass_filtered_derivative"
    ]
    error_rate_filter_cutoff_hz: float = Field(gt=0.0, le=100.0)
    perceptual_error_deadband_deg: float = Field(default=0.0, ge=0.0, le=5.0)
    perceptual_error_rate_deadband_deg_s: float = Field(default=0.0, ge=0.0, le=20.0)
    yde_gain: float = Field(gt=0.0, le=10.0)
    max_pilot_output_n: float = Field(gt=0.0, le=20.0)

    @field_validator(
        "skill_level",
        "tau0_s",
        "tau1_s",
        "ke",
        "kedot",
        "sigma_threshold",
        "sigma_beta",
        "k1",
        "t1_s",
        "k2_true",
        "t2_true_s",
        "alpha_m",
        "delta_t2_s",
        "neuromuscular_frequency_rad_s",
        "neuromuscular_damping",
        "remnant_rms_n",
        "remnant_bandwidth_hz",
        "error_rate_filter_cutoff_hz",
        "perceptual_error_deadband_deg",
        "perceptual_error_rate_deadband_deg_s",
        "yde_gain",
        "max_pilot_output_n",
        mode="before",
    )
    @classmethod
    def finite_parameters(cls, value: object) -> object:
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Hess parameters must be finite")
        return value

    @model_validator(mode="after")
    def internal_model_time_constant_is_positive(self) -> HessParameters:
        if self.t2_true_s + self.delta_t2_s <= 0.0:
            raise ValueError("Hess internal-model time constant must remain positive")
        return self

    @property
    def configuration_hash(self) -> str:
        material = json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()
        return hashlib.sha256(material).hexdigest()


class HessPitchMapping(FrozenModel):
    """Explicit modeled-force to X-Plane inceptor-ratio mapping."""

    pitch_gain_ratio_per_n: float | None = Field(default=None, gt=0.0)
    pitch_sign: float | None = None
    pitch_bias: float = Field(default=0.0, ge=-1.0, le=1.0)
    pitch_deadzone_n: float = Field(default=0.0, ge=0.0)
    pitch_limit: float = Field(default=0.30, gt=0.0, le=1.0)
    pitch_rate_limit_per_s: float | None = Field(default=None, gt=0.0)

    @field_validator(
        "pitch_gain_ratio_per_n",
        "pitch_sign",
        "pitch_bias",
        "pitch_deadzone_n",
        "pitch_limit",
        "pitch_rate_limit_per_s",
        mode="before",
    )
    @classmethod
    def mapping_values_are_finite(cls, value: object) -> object:
        if isinstance(value, int | float) and not isinstance(value, bool):
            if not math.isfinite(float(value)):
                raise ValueError("Hess pitch mapping values must be finite")
        return value

    @field_validator("pitch_sign")
    @classmethod
    def sign_is_explicit(cls, value: float | None) -> float | None:
        if value is not None and value not in {-1.0, 1.0}:
            raise ValueError("Hess pitch sign must be exactly -1 or 1")
        return value

    @model_validator(mode="after")
    def calibration_is_complete_or_absent(self) -> HessPitchMapping:
        if (self.pitch_gain_ratio_per_n is None) != (self.pitch_sign is None):
            raise ValueError("Hess pitch gain and sign calibration must be provided together")
        return self

    @property
    def calibrated(self) -> bool:
        return self.pitch_gain_ratio_per_n is not None and self.pitch_sign is not None

    @property
    def configuration_hash(self) -> str:
        material = json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()
        return hashlib.sha256(material).hexdigest()


class HessSkillEndpoint(FrozenModel):
    tau0_multiplier: float = Field(gt=0.0)
    tau1_multiplier: float = Field(gt=0.0)
    kedot_multiplier: float = Field(ge=0.0)
    sigma_threshold_multiplier: float = Field(gt=0.0)
    alpha_m: float = Field(gt=0.0, le=2.0)
    delta_t2_s: float = Field(ge=-1.0, le=1.0)
    remnant_rms_n: float = Field(ge=0.0)


class HessSkillEndpoints(FrozenModel):
    expert: HessSkillEndpoint
    novice: HessSkillEndpoint


class HessManifestParameters(FrozenModel):
    skill_mode: Literal["expert", "nominal", "novice", "custom", "continuous"]
    skill_level: float = Field(ge=0.0, le=1.0)
    tau0_s: float
    tau1_s: float
    ke: float
    kedot: float
    sigma_mode: Literal["hard_switch", "logistic_blend"]
    sigma_threshold: float
    sigma_beta: float
    k1: float
    t1_s: float
    k2_true: float
    t2_true_s: float
    alpha_m: float
    delta_t2_s: float
    internal_model_k: int
    neuromuscular_frequency_rad_s: float
    neuromuscular_damping: float
    remnant_rms_n: float
    remnant_bandwidth_hz: float
    remnant_seed: int
    error_rate_method: Literal[
        "backward_difference", "low_pass_filtered_derivative"
    ]
    error_rate_filter_cutoff_hz: float
    perceptual_error_deadband_deg: float = 0.0
    perceptual_error_rate_deadband_deg_s: float = 0.0
    yde_gain: float
    max_pilot_output_n: float


class HessParameterSources(FrozenModel):
    model_structure: Literal["paper_defined"]
    skill_directions: Literal["document_recommended"]
    numeric_values: Literal["engineering_initialization"]


class HessAxisOwnership(FrozenModel):
    pitch: Literal["hess"]
    roll: Literal["legacy"]
    yaw: Literal["legacy"]
    throttle: Literal["legacy"]


class HessMissionControlConfig(FrozenModel):
    """Conservative live-composition settings used while Hess is recalibrated."""

    composition: Literal["residual_over_legacy", "direct"] = "residual_over_legacy"
    authority_fraction: float = Field(default=0.15, gt=0.0, le=1.0)
    authority_ramp_s: float = Field(default=2.0, ge=0.0, le=30.0)
    residual_pitch_limit: float = Field(default=0.05, gt=0.0, le=0.30)
    final_pitch_rate_limit_per_s: float | None = Field(default=0.35, gt=0.0)
    final_pitch_acceleration_limit_per_s2: float | None = Field(default=1.0, gt=0.0)
    continuous_force_limit_warning_s: float = Field(default=1.0, gt=0.0, le=30.0)
    phase_authority_fractions: dict[str, float] = Field(default_factory=dict)

    @field_validator("phase_authority_fractions")
    @classmethod
    def phase_authority_is_bounded(cls, value: dict[str, float]) -> dict[str, float]:
        for phase, fraction in value.items():
            if not phase:
                raise ValueError("Hess phase authority requires a phase name")
            if not math.isfinite(fraction) or not 0.0 <= fraction <= 1.0:
                raise ValueError("Hess phase authority fractions must be within 0..1")
        return value


class HessModelManifest(FrozenModel):
    control_model_id: Literal["hess"]
    version: str
    source_implementation: str
    source_license: Literal["MIT"]
    validation_status: Literal["offline_shadow_only_uncalibrated"]
    supported_aircraft: tuple[str, ...]
    supported_tasks: tuple[str, ...]
    input_schema: str
    output_schema: str
    timing_model: Literal["fixed_control_loop"]
    axis_ownership: HessAxisOwnership
    parameter_sources: HessParameterSources
    parameters: HessManifestParameters
    skill_endpoints: HessSkillEndpoints
    xplane_pitch_mapping: HessPitchMapping
    mission_control: HessMissionControlConfig = Field(
        default_factory=HessMissionControlConfig
    )

    @classmethod
    def load(cls, path: Path) -> HessModelManifest:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise ValueError("Hess manifest must be a YAML mapping")
        return cls.model_validate(raw)

    def resolve_parameters(
        self,
        *,
        profile_id: str,
        profile_version: str,
        skill_level: str,
    ) -> HessParameters:
        base = self.parameters
        values = base.model_dump(exclude={"skill_mode"})
        if skill_level in {"experienced", "novice"}:
            endpoint = (
                self.skill_endpoints.expert
                if skill_level == "experienced"
                else self.skill_endpoints.novice
            )
            values.update(
                {
                    "skill_level": 1.0 if skill_level == "experienced" else 0.0,
                    "tau0_s": base.tau0_s * endpoint.tau0_multiplier,
                    "tau1_s": base.tau1_s * endpoint.tau1_multiplier,
                    "kedot": base.kedot * endpoint.kedot_multiplier,
                    "sigma_threshold": (
                        base.sigma_threshold * endpoint.sigma_threshold_multiplier
                    ),
                    "alpha_m": endpoint.alpha_m,
                    "delta_t2_s": endpoint.delta_t2_s,
                    "remnant_rms_n": endpoint.remnant_rms_n,
                }
            )
        values.update(
            {
                "controller_version": self.version,
                "profile_id": profile_id,
                "profile_version": profile_version,
            }
        )
        return HessParameters.model_validate(values)
