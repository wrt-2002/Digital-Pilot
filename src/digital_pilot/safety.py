from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from digital_pilot.types import AircraftStateSnapshot, ControlOutput, RunMode, SafetyDecision


class Compatibility(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    aircraft_ok: bool
    sop_ok: bool
    rule_set_ok: bool
    control_model_ok: bool

    @property
    def all_ok(self) -> bool:
        return self.aircraft_ok and self.sop_ok and self.rule_set_ok and self.control_model_ok


class AuthorityState(StrEnum):
    OBSERVE_ONLY = "OBSERVE_ONLY"
    SHADOW_ACTIVE = "SHADOW_ACTIVE"
    REVOKED = "REVOKED"
    FAULTED = "FAULTED"
    EMERGENCY_STOPPED = "EMERGENCY_STOPPED"


class AircraftStateContinuityMonitor:
    def __init__(
        self,
        max_wall_age_s: float = 2.0,
        max_sim_time_step_s: float = 5.0,
    ) -> None:
        self.max_wall_age_s = max_wall_age_s
        self.max_sim_time_step_s = max_sim_time_step_s
        self._last: AircraftStateSnapshot | None = None

    def observe(self, snapshot: AircraftStateSnapshot) -> None:
        age_s = (datetime.now(UTC) - snapshot.timestamp).total_seconds()
        if age_s > self.max_wall_age_s:
            raise ValueError(f"Snapshot is stale by {age_s:.3f}s")
        if snapshot.stale_signals:
            raise ValueError(f"Snapshot contains stale signals: {sorted(snapshot.stale_signals)}")
        previous = self._last
        if previous is not None:
            if snapshot.sequence <= previous.sequence:
                raise ValueError("Snapshot sequence duplicated or reordered")
            current_request = snapshot.request_sequence
            previous_request = previous.request_sequence
            if (
                current_request is not None
                and previous_request is not None
                and current_request <= previous_request
            ):
                raise ValueError("Request sequence duplicated or reordered")
            if snapshot.aircraft_id != previous.aircraft_id:
                raise ValueError("Aircraft identity changed during run")
            current_token = snapshot.aircraft_identity_token
            previous_token = previous.aircraft_identity_token
            if current_token and previous_token and current_token != previous_token:
                raise ValueError("Aircraft identity changed during run")
            current_time = snapshot.simulator_time_s
            previous_time = previous.simulator_time_s
            if current_time is not None and previous_time is not None:
                delta = current_time - previous_time
                if delta < 0.0:
                    raise ValueError("Simulator time regressed")
                if delta > self.max_sim_time_step_s:
                    raise ValueError(f"Simulator time jumped by {delta:.3f}s")
        self._last = snapshot


class ControlConflictDetector:
    def __init__(self, input_threshold: float = 0.05, persistence_s: float = 0.2) -> None:
        self.input_threshold = input_threshold
        self.persistence_s = persistence_s
        self._started_at: datetime | None = None

    def observe(
        self,
        autopilot_engaged: bool,
        physical_inputs: tuple[float, float, float],
        timestamp: datetime,
    ) -> bool:
        active = (
            autopilot_engaged and max(abs(item) for item in physical_inputs) > self.input_threshold
        )
        if not active:
            self._started_at = None
            return False
        if self._started_at is None:
            self._started_at = timestamp
        return (timestamp - self._started_at).total_seconds() >= self.persistence_s


class ControlAuthorityManager:
    """Fail-closed Phase-1 authority state machine; no write authority exists."""

    def __init__(self) -> None:
        self.state = AuthorityState.OBSERVE_ONLY
        self.reason: str | None = None

    def authorize(self, mode: RunMode, compatibility: Compatibility) -> bool:
        if self.state in {
            AuthorityState.REVOKED,
            AuthorityState.FAULTED,
            AuthorityState.EMERGENCY_STOPPED,
        }:
            return False
        allowed = mode in {RunMode.OFFLINE, RunMode.SHADOW} and compatibility.all_ok
        if allowed:
            self.state = AuthorityState.SHADOW_ACTIVE
        else:
            self.state = AuthorityState.REVOKED
            self.reason = "incompatible selection or unsupported mode"
        return allowed

    def revoke(self, reason: str) -> None:
        self.state = AuthorityState.REVOKED
        self.reason = reason

    def fault(self, reason: str) -> None:
        self.state = AuthorityState.FAULTED
        self.reason = reason

    def emergency_stop(self, reason: str) -> None:
        self.state = AuthorityState.EMERGENCY_STOPPED
        self.reason = reason


class SafetySupervisor:
    def review(
        self,
        output: ControlOutput,
        mode: RunMode,
        compatibility: Compatibility,
    ) -> SafetyDecision:
        reasons: list[str] = []
        if not compatibility.all_ok:
            reasons.append("incompatible package selection")
        if mode not in {RunMode.OFFLINE, RunMode.SHADOW}:
            reasons.append("phase 1 supports offline/shadow modes only")
        # Shadow output is safe to record, but never authorized for simulator write.
        if reasons:
            return SafetyDecision(allowed=False, reasons=tuple(reasons), output=None)
        return SafetyDecision(
            allowed=True,
            modified=False,
            reasons=("shadow recording only; simulator write prohibited",),
            output=output,
        )
