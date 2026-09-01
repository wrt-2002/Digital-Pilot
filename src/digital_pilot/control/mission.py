from __future__ import annotations

from digital_pilot.control.guidance import CognitiveTargetHold
from digital_pilot.control.hess import HessControlModel
from digital_pilot.control.hess_config import HessParameters, HessPitchMapping
from digital_pilot.control.models import BaseControlModel
from digital_pilot.full_mission import (
    ClosedLoopMissionController,
    FullMissionConfig,
    MissionGuidance,
)
from digital_pilot.types import (
    AircraftStateSnapshot,
    ControlOutput,
    FlightGuidanceCommand,
)


class _MissionLegacyDelegate(BaseControlModel):
    """Expose one already-computed mission output through the standard model seam."""

    control_model_id = "cykf08_closed_loop_v1"

    def __init__(self) -> None:
        self.current: ControlOutput | None = None

    def reset(self) -> None:
        self.current = None

    def compute(
        self,
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        dt_s: float | None = None,
    ) -> ControlOutput:
        del command, snapshot, dt_s
        if self.current is None:
            raise RuntimeError("Mission legacy control output is unavailable")
        return self.current


class HessMissionController:
    """Use Hess for pitch while retaining the reviewed mission controller on other axes."""

    def __init__(
        self,
        config: FullMissionConfig,
        parameters: HessParameters,
        mapping: HessPitchMapping,
    ) -> None:
        self.legacy = ClosedLoopMissionController(config)
        self._delegate = _MissionLegacyDelegate()
        self.hess = HessControlModel(parameters, mapping, self._delegate)
        self.target_hold = CognitiveTargetHold()

    def reset(self) -> None:
        self.legacy.reset()
        self._delegate.reset()
        self.hess.reset()
        self.target_hold.reset()

    def compute(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
    ) -> ControlOutput:
        legacy_output = self.legacy.compute(guidance, snapshot, dt_s)
        self._delegate.current = legacy_output
        command = guidance.to_flight_guidance(
            snapshot,
            valid_for_s=max(0.5, dt_s * 2.0),
        )
        held_command = self.target_hold.step(
            snapshot,
            command,
            current_phase=guidance.phase.value,
        )
        return self.hess.compute(held_command, snapshot, dt_s)
