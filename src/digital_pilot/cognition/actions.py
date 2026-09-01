from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from digital_pilot.types import FlightGuidanceCommand


class CognitiveAction(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    action_id: str = Field(default_factory=lambda: str(uuid4()))
    type: str = "cognitive"
    parameters: dict[str, Any] = Field(default_factory=dict)


class UpdateGoalAction(CognitiveAction):
    type: Literal["update_goal"] = "update_goal"


class RequestVisualAttentionAction(CognitiveAction):
    type: Literal["request_visual_attention"] = "request_visual_attention"


class RequestAuralAttentionAction(CognitiveAction):
    type: Literal["request_aural_attention"] = "request_aural_attention"


class RetrieveMemoryAction(CognitiveAction):
    type: Literal["retrieve_memory"] = "retrieve_memory"


class BuildImaginalRepresentationAction(CognitiveAction):
    type: Literal["build_imaginal"] = "build_imaginal"


class SemanticCockpitAction(CognitiveAction):
    type: Literal["semantic_cockpit"] = "semantic_cockpit"


class ManualActionRequest(CognitiveAction):
    type: Literal["manual_request"] = "manual_request"


class SpeechAction(CognitiveAction):
    type: Literal["speech"] = "speech"


class AbortAction(CognitiveAction):
    type: Literal["abort"] = "abort"


class ManualRequiredAction(CognitiveAction):
    type: Literal["manual_required"] = "manual_required"


class FlightGuidanceAction(CognitiveAction):
    type: Literal["flight_guidance"] = "flight_guidance"
    command: FlightGuidanceCommand


ACTION_TYPES: dict[str, type[CognitiveAction]] = {
    "update_goal": UpdateGoalAction,
    "request_visual_attention": RequestVisualAttentionAction,
    "request_aural_attention": RequestAuralAttentionAction,
    "retrieve_memory": RetrieveMemoryAction,
    "build_imaginal": BuildImaginalRepresentationAction,
    "semantic_cockpit": SemanticCockpitAction,
    "manual_request": ManualActionRequest,
    "speech": SpeechAction,
    "abort": AbortAction,
    "manual_required": ManualRequiredAction,
}


def action_from_dict(raw: dict[str, Any]) -> CognitiveAction:
    action_type = str(raw.get("type"))
    cls = ACTION_TYPES.get(action_type)
    if cls is None:
        raise ValueError(f"Unsupported cognitive action type: {action_type}")
    parameters = {key: value for key, value in raw.items() if key != "type"}
    return cls(parameters=parameters)
