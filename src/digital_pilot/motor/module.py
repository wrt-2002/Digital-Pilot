from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from digital_pilot.telemetry import TelemetryEvent, TelemetrySink


class MotorState(StrEnum):
    REQUESTED = "REQUESTED"
    PREPARING = "PREPARING"
    READY = "READY"
    INITIATING = "INITIATING"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"


class ContinuousActionPlan(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    action_id: str = Field(default_factory=lambda: str(uuid4()))
    semantic_control: str
    start_value: float
    target_value: float
    duration: float = Field(gt=0.0)
    microstep_interval: float = Field(gt=0.0)
    interpolation_mode: str = "linear"
    completion_tolerance: float = Field(default=0.01, ge=0.0)
    abort_conditions: tuple[str, ...] = ()
    verification_signal: str


class DiscreteActionRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    action_id: str = Field(default_factory=lambda: str(uuid4()))
    semantic_control: str
    target_state: bool | float | str
    verification_signal: str
    reason: str
    source_rule_id: str
    sop_step_id: str


class MotorTimingModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    preparation_ms: float = Field(default=100.0, ge=0.0)
    initiation_ms: float = Field(default=50.0, ge=0.0)
    verification_ms: float = Field(default=100.0, ge=0.0)


@dataclass
class ManualBuffer:
    action_id: str | None = None
    state: MotorState | None = None


@dataclass
class VocalBuffer:
    utterance: str | None = None


class MotorPreparationStage:
    name = "preparation"


class MotorInitiationStage:
    name = "initiation"


class MotorExecutionStage:
    name = "execution"


class DiscreteActionExecutor:
    """Phase-1 executor emits semantic shadow intent and never accesses XPC."""

    def execute(self, request: DiscreteActionRequest) -> dict[str, Any]:
        return {
            "mode": "shadow",
            "action_id": request.action_id,
            "semantic_control": request.semantic_control,
            "target_state": request.target_state,
            "verification_signal": request.verification_signal,
        }


class ContinuousActionExecutor:
    """Expands a continuous plan into semantic microsteps only."""

    def execute(self, plan: ContinuousActionPlan) -> tuple[float, ...]:
        count = max(1, round(plan.duration / plan.microstep_interval))
        if plan.interpolation_mode != "linear":
            raise ValueError(f"Unsupported interpolation mode: {plan.interpolation_mode}")
        return tuple(
            plan.start_value + (plan.target_value - plan.start_value) * (index / count)
            for index in range(1, count + 1)
        )


class MotorModule:
    def __init__(
        self,
        timing: MotorTimingModel,
        discrete: DiscreteActionExecutor,
        continuous: ContinuousActionExecutor,
        telemetry: TelemetrySink,
        run_id: str,
    ) -> None:
        self.timing = timing
        self.discrete = discrete
        self.continuous = continuous
        self.telemetry = telemetry
        self.run_id = run_id
        self.manual_buffer = ManualBuffer()
        self.vocal_buffer = VocalBuffer()
        self._emergency_stopped = False
        self._stop_reason: str | None = None

    def _transition(self, action_id: str, state: MotorState, payload: dict[str, Any]) -> None:
        duration_ms = {
            MotorState.PREPARING: self.timing.preparation_ms,
            MotorState.INITIATING: self.timing.initiation_ms,
            MotorState.VERIFYING: self.timing.verification_ms,
        }.get(state, 0.0)
        self.manual_buffer.action_id = action_id
        self.manual_buffer.state = state
        self.telemetry.emit(
            TelemetryEvent(
                run_id=self.run_id,
                event_type="motor.transition",
                module="motor",
                payload={
                    "action_id": action_id,
                    "state": state.value,
                    "duration_ms": duration_ms,
                    **payload,
                },
            )
        )

    def emergency_stop(self, reason: str) -> None:
        self._emergency_stopped = True
        self._stop_reason = reason
        if self.manual_buffer.action_id is not None:
            self._transition(
                self.manual_buffer.action_id,
                MotorState.INTERRUPTED,
                {"reason": reason, "emergency_stop": True},
            )
        else:
            self.telemetry.emit(
                TelemetryEvent(
                    run_id=self.run_id,
                    event_type="motor.emergency_stop",
                    module="motor",
                    payload={"reason": reason, "state": MotorState.INTERRUPTED.value},
                )
            )

    def _require_active(self) -> None:
        if self._emergency_stopped:
            raise RuntimeError(f"Motor module is emergency-stopped: {self._stop_reason}")

    def execute_discrete(self, request: DiscreteActionRequest) -> dict[str, Any]:
        self._require_active()
        for state in (
            MotorState.REQUESTED,
            MotorState.PREPARING,
            MotorState.READY,
            MotorState.INITIATING,
            MotorState.EXECUTING,
        ):
            self._require_active()
            self._transition(request.action_id, state, {"kind": "discrete"})
        output = self.discrete.execute(request)
        self._transition(request.action_id, MotorState.VERIFYING, output)
        self._transition(request.action_id, MotorState.COMPLETED, output)
        return output

    def execute_continuous(self, plan: ContinuousActionPlan) -> tuple[float, ...]:
        self._require_active()
        for state in (
            MotorState.REQUESTED,
            MotorState.PREPARING,
            MotorState.READY,
            MotorState.INITIATING,
            MotorState.EXECUTING,
        ):
            self._require_active()
            self._transition(plan.action_id, state, {"kind": "continuous"})
        microsteps = self.continuous.execute(plan)
        self._transition(
            plan.action_id,
            MotorState.VERIFYING,
            {"microstep_count": len(microsteps), "final": microsteps[-1]},
        )
        self._transition(
            plan.action_id,
            MotorState.COMPLETED,
            {"microstep_count": len(microsteps), "final": microsteps[-1]},
        )
        return microsteps


class MotorSubnetwork(MotorModule):
    pass
