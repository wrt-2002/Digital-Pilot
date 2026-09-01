from __future__ import annotations

import math
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RunMode(StrEnum):
    OFFLINE = "offline"
    SHADOW = "shadow"


class SemanticCategory(StrEnum):
    AIRCRAFT_STATE = "aircraft_state"
    COCKPIT_INSTRUMENT = "cockpit_instrument"
    COCKPIT_SWITCH = "cockpit_switch"
    CHECKLIST = "checklist"
    EXTERNAL_ENVIRONMENT = "external_environment"
    SOUND_WARNING = "sound_warning"
    SYSTEM_FAILURE = "system_failure"


class AircraftStateSnapshot(FrozenModel):
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    sequence: int = 0
    request_sequence: int | None = None
    simulator_time_s: float | None = None
    aircraft_id: str
    aircraft_identity_token: str | None = None
    signals: dict[str, float | bool | str | list[float]]
    source: Literal["fixture", "xpc"]
    stale_signals: frozenset[str] = frozenset()

    @field_validator("simulator_time_s")
    @classmethod
    def finite_simulator_time(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("simulator_time_s must be finite")
        return value

    @field_validator("signals")
    @classmethod
    def finite_numeric_signals(
        cls, value: dict[str, float | bool | str | list[float]]
    ) -> dict[str, float | bool | str | list[float]]:
        for name, signal in value.items():
            numbers = signal if isinstance(signal, list) else [signal]
            if any(isinstance(item, float) and not math.isfinite(item) for item in numbers):
                raise ValueError(f"Signal {name} must be finite")
        return value


class PerceptualObject(FrozenModel):
    object_id: str
    category: SemanticCategory
    semantic_control: str | None = None
    semantic_signal: str | None = None
    visual_region: str | None = None
    visual_position: tuple[float, float] | None = None
    visual_size: tuple[float, float] | None = None
    action_capability: str | None = None
    salience: float = Field(default=0.5, ge=0.0, le=1.0)
    value: Any = None
    attended: bool = False


CockpitObject = PerceptualObject
InstrumentObject = PerceptualObject
SwitchObject = PerceptualObject
ChecklistObject = PerceptualObject
ExternalVisualObject = PerceptualObject
AircraftStateFeature = PerceptualObject
WarningObject = PerceptualObject


class PerceptualScene(FrozenModel):
    timestamp: datetime
    objects: tuple[PerceptualObject, ...]
    snapshot_sequence: int

    def by_category(self, category: SemanticCategory) -> tuple[PerceptualObject, ...]:
        return tuple(item for item in self.objects if item.category == category)


class GuidanceTarget(FrozenModel):
    heading_deg: float | None = None
    airspeed_kt: float | None = None
    altitude_ft: float | None = None
    pitch_deg: float | None = None
    roll_deg: float | None = None
    vertical_speed_fpm: float | None = None

    @field_validator(
        "heading_deg",
        "airspeed_kt",
        "altitude_ft",
        "pitch_deg",
        "roll_deg",
        "vertical_speed_fpm",
    )
    @classmethod
    def finite_targets(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("Guidance targets must be finite")
        return value


class FlightGuidanceCommand(FrozenModel):
    command_id: str = Field(default_factory=lambda: str(uuid4()))
    target: GuidanceTarget
    reason: str
    source_rule_id: str
    sop_step_id: str | None = None
    phase: str | None = None
    source: str = "cognition"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    simulator_time_s: float | None = None
    valid_for_s: float = Field(default=2.0, gt=0.0, le=3600.0)
    valid: bool = True
    aircraft_id: str | None = None
    aircraft_identity_token: str | None = None

    @field_validator("simulator_time_s")
    @classmethod
    def finite_command_time(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("Guidance simulator time must be finite")
        return value


class ControlOutput(FrozenModel):
    control_model_id: str
    pitch: float = Field(ge=-1.0, le=1.0)
    roll: float = Field(ge=-1.0, le=1.0)
    yaw: float = Field(ge=-1.0, le=1.0)
    throttle: float | None = Field(default=None, ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SafetyDecision(FrozenModel):
    allowed: bool
    modified: bool = False
    reasons: tuple[str, ...] = ()
    output: ControlOutput | None = None
