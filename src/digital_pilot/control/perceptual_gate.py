"""Asynchronous visual sampling on the delivered simulation timeline."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Literal

from pydantic import ConfigDict, Field, field_validator

from digital_pilot import behavior
from digital_pilot.control.roll_config import RollContract

ChannelName = Literal["pitch", "roll", "yaw", "airspeed"]
CHANNELS: tuple[ChannelName, ...] = ("pitch", "roll", "yaw", "airspeed")


class SPMContract(RollContract):
    """Frozen, hashable-by-content Phase 1 contract with strict numeric inputs."""

    model_config = ConfigDict(strict=True, allow_inf_nan=False)


def finite_number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


class PerceptualChannelConfig(SPMContract):
    base_scan_interval_s: float = Field(default=0.20, gt=0, le=5)
    deadband: float = Field(default=0.10, ge=0, le=10)
    base_uncertainty: float = Field(default=0.05, ge=0, le=10)
    uncertainty_growth_per_s: float = Field(default=0.50, ge=0, le=50)
    extrapolation_weight: float = Field(default=0.60, ge=0, le=1)
    extrapolation_decay_s: float = Field(default=0.80, gt=0, le=10)
    internal_model_scale: float = Field(default=1, ge=0, le=100)
    initial_phase_offset_s: float = Field(default=0, ge=0, le=5)


class PerceptualGateConfig(SPMContract):
    enabled: bool = True
    channels: dict[ChannelName, PerceptualChannelConfig]

    @field_validator("channels")
    @classmethod
    def all_channels_present(
        cls,
        value: dict[ChannelName, PerceptualChannelConfig],
    ) -> dict[ChannelName, PerceptualChannelConfig]:
        if set(value) != set(CHANNELS):
            raise ValueError("Perception requires pitch, roll, yaw and airspeed")
        return value


class ChannelPerceptualSample(SPMContract):
    channel: ChannelName
    raw_error: float
    perceived_error: float
    age_s: float = Field(ge=0)
    uncertainty: float = Field(ge=0)
    refreshed: bool


class AsynchronousPerceptualGate:
    """The first delivery defines t=0. Unseen channels start with a neutral prediction."""

    def __init__(self, config: PerceptualGateConfig) -> None:
        self.config = config
        self.reset()

    def reset(self) -> None:
        self._time_s: float | None = None
        # Last delivery time, deadbanded observation, and simultaneous model output.
        self._anchors: dict[ChannelName, tuple[float, float, float]] = {}

    def step(
        self,
        raw_errors: Mapping[ChannelName, float],
        internal_model_outputs: Mapping[ChannelName, float],
        dt_s: float,
        *,
        scan_interval_overrides_s: Mapping[ChannelName, float] | None = None,
    ) -> dict[ChannelName, ChannelPerceptualSample]:
        if finite_number(dt_s, "dt_s") <= 0:
            raise ValueError("Perception needs positive dt_s")
        if set(raw_errors) != set(CHANNELS) or set(internal_model_outputs) != set(CHANNELS):
            raise ValueError("Expected observations and predictions for all four channels")
        overrides = scan_interval_overrides_s or {}
        for key, interval in overrides.items():
            if key not in CHANNELS or finite_number(interval, "scan interval") <= 0:
                raise ValueError("Invalid scan interval override")
        now = 0.0 if self._time_s is None else self._time_s + dt_s
        samples: dict[ChannelName, ChannelPerceptualSample] = {}
        anchors = self._anchors.copy()
        for channel in CHANNELS:
            cfg = self.config.channels[channel]
            raw = finite_number(raw_errors[channel], channel)
            model = finite_number(internal_model_outputs[channel], channel)
            anchor = anchors.get(channel)
            last, error, prediction = anchor or (0.0, 0.0, model)
            age = now - last
            interval = overrides.get(channel, cfg.base_scan_interval_s)
            due = cfg.initial_phase_offset_s if anchor is None else interval
            refresh = not self.config.enabled or age + 1e-12 >= due
            if refresh:
                error = math.copysign(max(0, abs(raw) - cfg.deadband), raw)
                anchors[channel] = now, error, model
                age = 0.0
            else:
                correction = (
                    cfg.extrapolation_weight * cfg.internal_model_scale * (model - prediction)
                )
                error -= correction * math.exp(-age / cfg.extrapolation_decay_s)
            samples[channel] = ChannelPerceptualSample(
                channel=channel,
                raw_error=raw,
                perceived_error=error,
                age_s=age,
                uncertainty=cfg.base_uncertainty + cfg.uncertainty_growth_per_s * age,
                refreshed=refresh,
            )
        self._anchors, self._time_s = anchors, now
        for sample in samples.values():
            if sample.refreshed:
                behavior.point(
                    "cognition",
                    "perceptual_refresh",
                    source="perceptual_gate",
                    time_s=now,
                    scan_interval_s=overrides.get(
                        sample.channel, self.config.channels[sample.channel].base_scan_interval_s
                    ),
                    **sample.model_dump(),
                )
        return samples
