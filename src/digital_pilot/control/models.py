from __future__ import annotations

import inspect
from collections.abc import Callable, Iterator
from typing import Protocol

from digital_pilot.types import (
    AircraftStateSnapshot,
    ControlOutput,
    FlightGuidanceCommand,
)


class ControlModel(Protocol):
    control_model_id: str
    version: str
    supported_aircraft: tuple[str, ...]
    supported_tasks: tuple[str, ...]
    input_schema: str
    output_schema: str
    parameter_schema: str
    timing_model: str
    limitations: tuple[str, ...]
    validation_status: str

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput: ...


def _clip(value: float) -> float:
    return max(-1.0, min(1.0, value))


def _numeric_signal(snapshot: AircraftStateSnapshot, name: str) -> float:
    value = snapshot.signals.get(name, 0.0)
    if isinstance(value, list | str):
        raise TypeError(f"Expected scalar numeric signal {name}, got {value!r}")
    return float(value)


class BaseControlModel:
    version = "1.0.0"
    supported_aircraft: tuple[str, ...] = ("*",)
    supported_tasks: tuple[str, ...] = ("*",)
    input_schema = "FlightGuidanceCommand+AircraftStateSnapshot/v1"
    output_schema = "ControlOutput/v1"
    parameter_schema = "mapping/v1"
    timing_model = "per cognitive loop"
    limitations: tuple[str, ...] = ("Research shadow model; not flight-certified",)
    validation_status = "shadow_only"


class CascadedPidControlModel(BaseControlModel):
    control_model_id = "cascaded_pid"

    def __init__(self, parameters: dict[str, float]) -> None:
        self.parameters = parameters

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        del dt_s
        target = command.target
        pitch_error = (target.pitch_deg or 0.0) - _numeric_signal(snapshot, "attitude.pitch_deg")
        roll_error = (target.roll_deg or 0.0) - _numeric_signal(snapshot, "attitude.roll_deg")
        heading_error = 0.0
        if target.heading_deg is not None:
            current = _numeric_signal(snapshot, "navigation.heading_deg")
            heading_error = (target.heading_deg - current + 180.0) % 360.0 - 180.0
        return ControlOutput(
            control_model_id=self.control_model_id,
            pitch=_clip(pitch_error * self.parameters.get("pitch_kp", 0.04)),
            roll=_clip(roll_error * self.parameters.get("roll_kp", 0.05)),
            yaw=_clip(heading_error * self.parameters.get("heading_kp", 0.01)),
            throttle=None,
            metadata={
                "mode": "shadow",
                "source_command_id": command.command_id,
                "parameters": dict(self.parameters),
            },
        )


class PaperDiscreteControlLawModel(BaseControlModel):
    control_model_id = "paper_discrete_control_law"
    limitations = (
        "Paper replication only",
        "Coefficients and targets are experiment-specific",
        "Never a default safety controller",
    )

    def __init__(self, parameters: dict[str, float]) -> None:
        self.parameters = parameters

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        del dt_s
        pitch = _numeric_signal(snapshot, "attitude.pitch_deg")
        roll = _numeric_signal(snapshot, "attitude.roll_deg")
        heading = _numeric_signal(snapshot, "navigation.heading_deg")
        target = command.target
        return ControlOutput(
            control_model_id=self.control_model_id,
            pitch=_clip(((target.pitch_deg or 0.0) - pitch) * self.parameters["pitch_k"]),
            roll=_clip(((target.roll_deg or 0.0) - roll) * self.parameters["roll_k"]),
            yaw=_clip(((target.heading_deg or heading) - heading) * self.parameters["yaw_k"]),
            metadata={"profile": "paper_replication", "mode": "shadow"},
        )


class DirectControlModel(BaseControlModel):
    control_model_id = "direct"

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        del snapshot, dt_s
        target = command.target
        return ControlOutput(
            control_model_id=self.control_model_id,
            pitch=_clip((target.pitch_deg or 0.0) / 20.0),
            roll=_clip((target.roll_deg or 0.0) / 30.0),
            yaw=0.0,
            metadata={"mode": "shadow"},
        )


class ReplayControlModel(BaseControlModel):
    control_model_id = "replay"

    def __init__(self, outputs: Iterator[ControlOutput]) -> None:
        self.outputs = outputs

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        del command, snapshot, dt_s
        return next(self.outputs)


class ExternalControlModelAdapter(BaseControlModel):
    control_model_id = "external_adapter"

    def __init__(
        self,
        callback: Callable[[FlightGuidanceCommand, AircraftStateSnapshot], ControlOutput],
    ) -> None:
        self.callback = callback

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        del dt_s
        return self.callback(command, snapshot)


class NullControlModel(BaseControlModel):
    control_model_id = "null"
    validation_status = "safe_default"

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        del snapshot, dt_s
        return ControlOutput(
            control_model_id=self.control_model_id,
            pitch=0.0,
            roll=0.0,
            yaw=0.0,
            throttle=None,
            metadata={"mode": "no_output", "source_command_id": command.command_id},
        )


class ControlModelRegistry:
    def __init__(self) -> None:
        self._models: dict[tuple[str, str], ControlModel] = {}

    def register(self, model: ControlModel) -> None:
        self._models[(model.control_model_id, model.version)] = model

    def get(self, model_id: str, version: str) -> ControlModel:
        try:
            return self._models[(model_id, version)]
        except KeyError as exc:
            raise KeyError(f"Unknown control model {model_id}@{version}") from exc


class ControlModelLayer:
    def __init__(self, registry: ControlModelRegistry) -> None:
        self.registry = registry

    def compute(
        self,
        model_id: str,
        version: str,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        model = self.registry.get(model_id, version)
        try:
            parameters = inspect.signature(model.compute).parameters.values()
            accepts_timestep = any(
                parameter.kind is inspect.Parameter.VAR_POSITIONAL
                for parameter in parameters
            ) or len(tuple(parameters)) >= 3
            if dt_s is not None and accepts_timestep:
                return model.compute(command, snapshot, dt_s)
            return model.compute(command, snapshot)
        except Exception as exc:
            fallback = NullControlModel().compute(command, snapshot, dt_s)
            return fallback.model_copy(
                update={
                    "metadata": {
                        **fallback.metadata,
                        "fallback_from": model_id,
                        "fault_type": type(exc).__name__,
                    }
                }
            )
