from __future__ import annotations

from datetime import UTC, datetime

from digital_pilot.types import AircraftStateSnapshot, FlightGuidanceCommand


class GuidanceValidityError(RuntimeError):
    """A cognitive target or its aircraft-state context is unsafe to reuse."""


class CognitiveTargetHold:
    """Hold the last valid cognitive target across faster control-loop ticks.

    The module owns freshness, identity, phase and ordering invariants. Callers either receive the
    original immutable target or an exception; no permissive fallback is manufactured here.
    """

    def __init__(self, *, max_snapshot_age_s: float = 2.0) -> None:
        if max_snapshot_age_s <= 0.0:
            raise ValueError("max_snapshot_age_s must be positive")
        self.max_snapshot_age_s = float(max_snapshot_age_s)
        self._current: FlightGuidanceCommand | None = None
        self._last_snapshot: AircraftStateSnapshot | None = None

    @property
    def current(self) -> FlightGuidanceCommand | None:
        return self._current

    def reset(self) -> None:
        self._current = None
        self._last_snapshot = None

    def step(
        self,
        snapshot: AircraftStateSnapshot,
        new_command: FlightGuidanceCommand | None = None,
        *,
        current_phase: str | None = None,
    ) -> FlightGuidanceCommand:
        self._validate_snapshot(snapshot)
        candidate = new_command if new_command is not None else self._current
        if candidate is None:
            raise GuidanceValidityError("No cognitive guidance target is available")
        self._validate_command(candidate, snapshot, current_phase)
        if new_command is not None:
            self._current = new_command
        self._last_snapshot = snapshot
        return candidate

    def _validate_snapshot(self, snapshot: AircraftStateSnapshot) -> None:
        age_s = (datetime.now(UTC) - snapshot.timestamp).total_seconds()
        if age_s > self.max_snapshot_age_s:
            raise GuidanceValidityError(f"Aircraft snapshot is stale by {age_s:.3f}s")
        if snapshot.stale_signals:
            raise GuidanceValidityError(
                f"Aircraft snapshot contains stale signals: {sorted(snapshot.stale_signals)}"
            )
        previous = self._last_snapshot
        if previous is None:
            return
        if snapshot.sequence <= previous.sequence:
            raise GuidanceValidityError("Aircraft snapshot sequence regressed or repeated")
        if (
            snapshot.request_sequence is not None
            and previous.request_sequence is not None
            and snapshot.request_sequence <= previous.request_sequence
        ):
            raise GuidanceValidityError("Aircraft request sequence regressed or repeated")
        if previous.request_sequence is not None and snapshot.request_sequence is None:
            raise GuidanceValidityError("Aircraft request sequence disappeared")
        if snapshot.aircraft_id != previous.aircraft_id:
            raise GuidanceValidityError("Aircraft identity changed while guidance was held")
        if (
            snapshot.aircraft_identity_token
            and previous.aircraft_identity_token
            and snapshot.aircraft_identity_token != previous.aircraft_identity_token
        ):
            raise GuidanceValidityError("Aircraft identity token changed while guidance was held")
        if (
            previous.aircraft_identity_token is not None
            and snapshot.aircraft_identity_token is None
        ):
            raise GuidanceValidityError("Aircraft identity token disappeared")
        if snapshot.simulator_time_s is not None and previous.simulator_time_s is not None:
            if snapshot.simulator_time_s < previous.simulator_time_s:
                raise GuidanceValidityError("Simulator time regressed while guidance was held")
        if previous.simulator_time_s is not None and snapshot.simulator_time_s is None:
            raise GuidanceValidityError("Simulator time disappeared")

    @staticmethod
    def _validate_command(
        command: FlightGuidanceCommand,
        snapshot: AircraftStateSnapshot,
        current_phase: str | None,
    ) -> None:
        if not command.valid:
            raise GuidanceValidityError("Cognitive guidance is explicitly invalid")
        if command.aircraft_id is not None and command.aircraft_id != snapshot.aircraft_id:
            raise GuidanceValidityError("Cognitive guidance aircraft identity does not match")
        if (
            command.aircraft_identity_token is not None
            and command.aircraft_identity_token != snapshot.aircraft_identity_token
        ):
            raise GuidanceValidityError("Cognitive guidance aircraft identity token does not match")
        if (
            command.phase is not None
            and current_phase is not None
            and command.phase != current_phase
        ):
            raise GuidanceValidityError("Cognitive guidance mission phase no longer matches")
        if command.simulator_time_s is not None and snapshot.simulator_time_s is not None:
            age_s = snapshot.simulator_time_s - command.simulator_time_s
            if age_s < 0.0:
                raise GuidanceValidityError("Cognitive guidance is from future simulator time")
        else:
            age_s = (snapshot.timestamp - command.created_at).total_seconds()
            if age_s < 0.0:
                raise GuidanceValidityError("Cognitive guidance creation time is in the future")
        if age_s > command.valid_for_s:
            raise GuidanceValidityError(f"Cognitive guidance expired by {age_s:.3f}s")
