from __future__ import annotations

import math

from digital_pilot.control.guidance import CognitiveTargetHold
from digital_pilot.control.hess import HessControlModel
from digital_pilot.control.hess_config import HessParameters, HessPitchMapping
from digital_pilot.control.models import BaseControlModel
from digital_pilot.full_mission import (
    ClosedLoopMissionController,
    FullMissionConfig,
    MissionGuidance,
    mission_pitch_reference,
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
        *,
        control_period_s: float = 0.1,
        cognitive_update_period_s: float = 0.5,
        guidance_valid_for_s: float = 1.0,
    ) -> None:
        if not math.isfinite(control_period_s) or control_period_s <= 0.0:
            raise ValueError("Hess mission control period must be finite and positive")
        if not math.isfinite(cognitive_update_period_s) or cognitive_update_period_s <= 0.0:
            raise ValueError("Cognitive update period must be finite and positive")
        if guidance_valid_for_s <= cognitive_update_period_s:
            raise ValueError("Guidance validity must exceed the cognitive update period")
        self.config = config
        self.control_period_s = float(control_period_s)
        self.cognitive_update_period_s = float(cognitive_update_period_s)
        self.guidance_valid_for_s = float(guidance_valid_for_s)
        self.legacy = ClosedLoopMissionController(config)
        self._delegate = _MissionLegacyDelegate()
        self.hess = HessControlModel(parameters, mapping, self._delegate)
        self.target_hold = CognitiveTargetHold()
        self._last_guidance: MissionGuidance | None = None
        self._last_pitch_reference_deg: float | None = None
        self._last_cognitive_update_s: float | None = None

    def reset(self) -> None:
        self.legacy.reset()
        self._delegate.reset()
        self.hess.reset()
        self.target_hold.reset()
        self._last_guidance = None
        self._last_pitch_reference_deg = None
        self._last_cognitive_update_s = None

    def compute(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
    ) -> ControlOutput:
        pitch_reference = mission_pitch_reference(self.config, guidance, snapshot)
        current_time_s = (
            snapshot.simulator_time_s
            if snapshot.simulator_time_s is not None
            else snapshot.timestamp.timestamp()
        )
        semantic_changed = (
            guidance != self._last_guidance
            or self._last_pitch_reference_deg is None
            or not math.isclose(pitch_reference, self._last_pitch_reference_deg)
        )
        update_due = (
            self._last_cognitive_update_s is None
            or current_time_s - self._last_cognitive_update_s
            >= self.cognitive_update_period_s
        )
        command = None
        if semantic_changed or update_due:
            command = guidance.to_flight_guidance(
                snapshot,
                valid_for_s=self.guidance_valid_for_s,
                pitch_reference_deg=pitch_reference,
            )
        held_command = self.target_hold.step(
            snapshot,
            command,
            current_phase=guidance.phase.value,
        )
        if command is not None:
            self._last_guidance = guidance
            self._last_pitch_reference_deg = pitch_reference
            self._last_cognitive_update_s = current_time_s
        legacy_output = self.legacy.compute(guidance, snapshot, dt_s)
        self._delegate.current = legacy_output
        return self.hess.compute_with_legacy_output(
            held_command,
            snapshot,
            legacy_output,
            self.control_period_s,
        )
