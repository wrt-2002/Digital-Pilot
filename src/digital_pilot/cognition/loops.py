from __future__ import annotations

from enum import StrEnum
from typing import Any

from digital_pilot import behavior
from digital_pilot.telemetry import TelemetryEvent, TelemetrySink
from digital_pilot.types import (
    AircraftStateSnapshot,
    FlightGuidanceCommand,
    GuidanceTarget,
)


class DynamicControlPhase(StrEnum):
    ATTEND = "ATTEND"
    PERCEIVE = "PERCEIVE"
    ENCODE = "ENCODE"
    DECIDE = "DECIDE"
    REQUEST_CONTROL = "REQUEST_CONTROL"
    WAIT_FOR_MOTOR = "WAIT_FOR_MOTOR"
    VERIFY = "VERIFY"
    REPEAT = "REPEAT"


class DynamicControlCognitiveLoop:
    def __init__(
        self,
        telemetry: TelemetrySink,
        run_id: str,
        profile: dict[str, Any],
    ) -> None:
        self.telemetry = telemetry
        self.run_id = run_id
        self.profile = profile

    def step(self, snapshot: AircraftStateSnapshot) -> FlightGuidanceCommand:
        for phase in DynamicControlPhase:
            behavior.point(
                "cognition", "dynamic_control.state", source="shadow_dynamic_control",
                cognitive_phase=phase.value, status_detail="declared_phase",
                observed_sample_sequence=snapshot.sequence,
            )
            self.telemetry.emit(
                TelemetryEvent(
                    run_id=self.run_id,
                    event_type="cognitive.dynamic_control_phase",
                    module="dynamic_control_loop",
                    payload={"phase": phase.value, "snapshot_sequence": snapshot.sequence},
                )
            )
        targets = self.profile.get("engineering_targets", {})
        return FlightGuidanceCommand(
            target=GuidanceTarget(
                heading_deg=targets.get("heading_deg"),
                airspeed_kt=targets.get("airspeed_kt"),
                pitch_deg=targets.get("pitch_deg"),
                roll_deg=targets.get("roll_deg", 0.0),
            ),
            reason="configured take-off shadow target",
            source_rule_id="tasks.takeoff.dynamic_control",
            sop_step_id="takeoff.shadow_control",
            phase="TAKEOFF",
            source="dynamic_control_cognition",
            created_at=snapshot.timestamp,
            simulator_time_s=snapshot.simulator_time_s,
            aircraft_id=snapshot.aircraft_id,
            aircraft_identity_token=snapshot.aircraft_identity_token,
        )
