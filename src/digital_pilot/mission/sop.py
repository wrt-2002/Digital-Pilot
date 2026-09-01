from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChecklistCognitivePhase(StrEnum):
    ATTEND_CHECKLIST = "ATTEND_CHECKLIST"
    ENCODE_CHECKLIST_ITEM = "ENCODE_CHECKLIST_ITEM"
    FORM_ITEM_REPRESENTATION = "FORM_ITEM_REPRESENTATION"
    ATTEND_AIRCRAFT_COMPONENT = "ATTEND_AIRCRAFT_COMPONENT"
    ENCODE_COMPONENT_STATE = "ENCODE_COMPONENT_STATE"
    FORM_STATUS_REPRESENTATION = "FORM_STATUS_REPRESENTATION"
    DECIDE_AND_ACT_OR_ADVANCE = "DECIDE_AND_ACT_OR_ADVANCE"


class SopAction(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    semantic_control: str
    target_state: bool | float | str
    hold_seconds: float = Field(default=0.0, ge=0.0)


class VerificationPredicate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    operator: Literal["equals", "within_limit", "finite_observation"] = "equals"
    value: bool | float | str | None = None
    limit_name: str | None = None


class SopStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    step_id: str
    checklist_text: str
    target_component: str
    expected_state: bool | float | str
    semantic_action: dict[str, Any] | None
    actions: tuple[SopAction, ...] = ()
    verification: str
    verification_predicate: VerificationPredicate | None = None
    timeout: float
    failure_action: str
    competencies: tuple[str, ...]

    @model_validator(mode="after")
    def validate_actions(self) -> SopStep:
        if self.semantic_action is not None and self.actions:
            raise ValueError("Use semantic_action or actions, not both")
        return self

    @property
    def action_sequence(self) -> tuple[SopAction, ...]:
        if self.actions:
            return self.actions
        if self.semantic_action is None:
            return ()
        return (SopAction.model_validate(self.semantic_action),)


class SopPackage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    schema_version: Literal["1.0"]
    sop_package_id: str
    version: str
    compatible_aircraft: tuple[str, ...]
    task: str
    steps: tuple[SopStep, ...]

    @classmethod
    def load(cls, path: Path) -> SopPackage:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class Mission(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    mission_id: str
    version: str
    phases: tuple[str, ...]
    enabled_phase1_phases: tuple[str, ...]

    @classmethod
    def load(cls, path: Path) -> Mission:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class MissionEngine:
    def __init__(self, mission: Mission) -> None:
        self.mission = mission
        self.phase_index = 0

    @property
    def current_phase(self) -> str:
        return self.mission.enabled_phase1_phases[self.phase_index]

    def advance(self) -> str | None:
        self.phase_index += 1
        if self.phase_index >= len(self.mission.enabled_phase1_phases):
            return None
        return self.current_phase


class SopEngine:
    """Data-driven SOP cursor; cognition remains in reusable rules."""

    phases = tuple(ChecklistCognitivePhase)

    def __init__(self, package: SopPackage) -> None:
        self.package = package
        self.step_index = 0
        self.phase_index = 0

    @property
    def current_step(self) -> SopStep:
        return self.package.steps[self.step_index]

    @property
    def current_phase(self) -> ChecklistCognitivePhase:
        return self.phases[self.phase_index]

    @property
    def complete(self) -> bool:
        return self.step_index >= len(self.package.steps)

    def advance_phase(self) -> None:
        if self.current_phase == ChecklistCognitivePhase.DECIDE_AND_ACT_OR_ADVANCE:
            self.step_index += 1
            self.phase_index = 0
        else:
            self.phase_index += 1
