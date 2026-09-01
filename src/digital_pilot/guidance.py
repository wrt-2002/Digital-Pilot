from __future__ import annotations

from digital_pilot.types import FlightGuidanceCommand


class GuidanceLayer:
    """Semantic boundary between cognition and aircraft-independent control models."""

    def validate(self, command: FlightGuidanceCommand) -> FlightGuidanceCommand:
        target = command.target
        if all(
            value is None
            for value in (
                target.heading_deg,
                target.airspeed_kt,
                target.altitude_ft,
                target.pitch_deg,
                target.roll_deg,
                target.vertical_speed_fpm,
            )
        ):
            raise ValueError("A guidance command must contain at least one semantic target")
        return command
