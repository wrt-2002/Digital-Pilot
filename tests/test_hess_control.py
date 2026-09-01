from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from digital_pilot.control.guidance import CognitiveTargetHold, GuidanceValidityError
from digital_pilot.types import AircraftStateSnapshot, FlightGuidanceCommand, GuidanceTarget


def _snapshot(
    sequence: int,
    simulator_time_s: float,
    *,
    aircraft_id: str = "c172",
    identity_token: str = "c172-token",
    timestamp: datetime | None = None,
    stale_signals: frozenset[str] = frozenset(),
) -> AircraftStateSnapshot:
    return AircraftStateSnapshot(
        timestamp=timestamp or datetime.now(UTC),
        sequence=sequence,
        request_sequence=sequence,
        simulator_time_s=simulator_time_s,
        aircraft_id=aircraft_id,
        aircraft_identity_token=identity_token,
        signals={"attitude.pitch_deg": 0.0},
        source="fixture",
        stale_signals=stale_signals,
    )


def _command(
    command_id: str,
    *,
    pitch_deg: float,
    simulator_time_s: float,
    phase: str = "CLIMB",
    valid_for_s: float = 1.0,
    valid: bool = True,
) -> FlightGuidanceCommand:
    return FlightGuidanceCommand(
        command_id=command_id,
        target=GuidanceTarget(pitch_deg=pitch_deg),
        reason="test cognitive target",
        source_rule_id="test.rule",
        phase=phase,
        source="cognition",
        simulator_time_s=simulator_time_s,
        valid_for_s=valid_for_s,
        valid=valid,
        aircraft_id="c172",
        aircraft_identity_token="c172-token",
    )


def test_cognitive_target_is_held_when_cognition_has_no_new_output() -> None:
    hold = CognitiveTargetHold(max_snapshot_age_s=2.0)
    first = _command("intent-a", pitch_deg=5.0, simulator_time_s=10.0)

    assert hold.step(_snapshot(1, 10.0), first, current_phase="CLIMB") is first
    assert hold.step(_snapshot(2, 10.1), current_phase="CLIMB") is first
    assert hold.step(_snapshot(3, 10.2), current_phase="CLIMB") is first


def test_new_cognitive_target_replaces_the_held_target() -> None:
    hold = CognitiveTargetHold()
    first = _command("intent-a", pitch_deg=5.0, simulator_time_s=10.0)
    second = _command("intent-b", pitch_deg=2.0, simulator_time_s=10.1)

    hold.step(_snapshot(1, 10.0), first, current_phase="CLIMB")
    assert hold.step(_snapshot(2, 10.1), second, current_phase="CLIMB") is second
    assert hold.step(_snapshot(3, 10.2), current_phase="CLIMB") is second


def test_reset_discards_the_held_target() -> None:
    hold = CognitiveTargetHold()
    hold.step(
        _snapshot(1, 10.0),
        _command("intent", pitch_deg=5.0, simulator_time_s=10.0),
        current_phase="CLIMB",
    )

    hold.reset()

    with pytest.raises(GuidanceValidityError, match="No cognitive guidance"):
        hold.step(_snapshot(2, 10.1), current_phase="CLIMB")


@pytest.mark.parametrize(
    ("snapshot", "command", "phase", "message"),
    [
        (
            _snapshot(2, 10.1, stale_signals=frozenset({"attitude.pitch_deg"})),
            None,
            "CLIMB",
            "stale signals",
        ),
        (_snapshot(2, 11.1), None, "CLIMB", "expired"),
        (_snapshot(2, 10.1, aircraft_id="other"), None, "CLIMB", "identity"),
        (
            _snapshot(2, 10.1, identity_token="other-token"),
            None,
            "CLIMB",
            "identity",
        ),
        (_snapshot(2, 9.9), None, "CLIMB", "Simulator time regressed"),
        (_snapshot(2, 10.1), None, "CRUISE", "mission phase"),
        (
            _snapshot(2, 10.1),
            _command(
                "invalid", pitch_deg=5.0, simulator_time_s=10.1, valid=False
            ),
            "CLIMB",
            "invalid",
        ),
    ],
)
def test_cognitive_target_hold_fails_closed(
    snapshot: AircraftStateSnapshot,
    command: FlightGuidanceCommand | None,
    phase: str,
    message: str,
) -> None:
    hold = CognitiveTargetHold(max_snapshot_age_s=2.0)
    hold.step(
        _snapshot(1, 10.0),
        _command("intent", pitch_deg=5.0, simulator_time_s=10.0),
        current_phase="CLIMB",
    )

    with pytest.raises(GuidanceValidityError, match=message):
        hold.step(snapshot, command, current_phase=phase)


def test_cognitive_target_hold_rejects_stale_wall_timestamp_and_reordered_sequence() -> None:
    hold = CognitiveTargetHold(max_snapshot_age_s=0.5)
    hold.step(
        _snapshot(1, 10.0),
        _command("intent", pitch_deg=5.0, simulator_time_s=10.0),
        current_phase="CLIMB",
    )

    stale = _snapshot(
        2,
        10.1,
        timestamp=datetime.now(UTC) - timedelta(seconds=1.0),
    )
    with pytest.raises(GuidanceValidityError, match="snapshot is stale"):
        hold.step(stale, current_phase="CLIMB")

    with pytest.raises(GuidanceValidityError, match="sequence"):
        hold.step(_snapshot(1, 10.2), current_phase="CLIMB")


def test_guidance_target_rejects_non_finite_values() -> None:
    with pytest.raises(ValueError, match="finite"):
        GuidanceTarget(pitch_deg=float("nan"))
