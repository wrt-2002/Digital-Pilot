from __future__ import annotations

import hashlib
import json
import math
from typing import Literal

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
