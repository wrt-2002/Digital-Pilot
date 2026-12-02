from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal
from uuid import uuid4

import yaml
from pydantic import ConfigDict, Field, model_validator

from digital_pilot import behavior
from digital_pilot.ground_control import (
    ControlledWriteGateway,
    GroundAuthorityState,
    GroundControlAuthorityManager,
    GroundWriteSafetySupervisor,
    JsonlWriteAudit,
    WriteAuditRecord,
    WriteIntent,
)
from digital_pilot.provenance import GroundWriteAuthorization, SceneBaseline
from digital_pilot.types import AircraftStateSnapshot, FrozenModel


class G9DiscreteConfig(FrozenModel):
    enabled: bool
    approval_status: Literal["approved", "pending", "rejected"]
    semantic_action: str
    dataref: str
    readback_signal: str
    allowed_values: tuple[float, float]
    tolerance: float = Field(ge=0.0)
    lease_ttl_s: float = Field(gt=0.0, le=30.0)
    max_writes: int = Field(ge=3, le=10)
    restoration: Literal["exact_original"]

    @model_validator(mode="after")
    def approved_if_enabled(self) -> G9DiscreteConfig:
        if self.enabled and self.approval_status != "approved":
            raise ValueError("Enabled G9 action must be approved")
        return self


class AxisEnvelope(FrozenModel):
    enabled: bool = False
    approval_status: Literal["approved", "pending", "rejected"] = "pending"
    dataref: str | None = None
    readback_signal: str | None = None
    readback_dataref: str | None = None
    ctrl_index: int | None = Field(default=None, ge=0, le=2)
    neutral: float | None = None
    step: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    max_rate_per_s: float | None = None
    hold_s: float | None = None
    tolerance: float | None = None
    deadband: float | None = None
    watchdog_s: float | None = None

    @model_validator(mode="after")
    def complete_if_enabled(self) -> AxisEnvelope:
        required = (
            self.dataref,
            self.readback_signal,
            self.readback_dataref,
            self.ctrl_index,
            self.neutral,
            self.step,
            self.minimum,
            self.maximum,
            self.max_rate_per_s,
            self.hold_s,
            self.tolerance,
            self.deadband,
            self.watchdog_s,
        )
        if self.enabled and (
            self.approval_status != "approved" or any(v is None for v in required)
        ):
            raise ValueError("Enabled G10 axis requires approved complete limits")
        if self.enabled and self.minimum is not None and self.maximum is not None:
            if self.minimum >= self.maximum:
                raise ValueError("Axis minimum must be below maximum")
        return self


class G10ContinuousConfig(FrozenModel):
    enabled: bool = False
    approval_status: Literal["approved", "pending", "rejected"] = "pending"
    axes: dict[Literal["pitch", "roll", "yaw"], AxisEnvelope] = Field(default_factory=dict)

    @model_validator(mode="after")
    def enabled_axes_required(self) -> G10ContinuousConfig:
        if self.enabled and (
            self.approval_status != "approved"
            or not any(axis.enabled for axis in self.axes.values())
        ):
            raise ValueError("Enabled G10 requires at least one approved axis")
        return self


class TaxiEnvelope(FrozenModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    enabled: bool = False
    approval_status: Literal["approved", "pending", "rejected"] = "pending"
    route_id: str | None = None
    maximum_speed_kt: float | None = None
    maximum_heading_error_deg: float | None = None
    maximum_lateral_error_m: float | None = None
    maximum_turn_rate_deg_s: float | None = None
    stopping_distance_m: float | None = None
    abort_speed_kt: float | None = None
    watchdog_s: float | None = None
    target_distance_m: float | None = None
    maximum_duration_s: float | None = None
    throttle_dataref: str | None = None
    throttle_readback_dataref: str | None = None
    brake_dataref: str | None = None
    brake_readback_dataref: str | None = None
    latitude_dataref: str | None = None
    longitude_dataref: str | None = None
    heading_dataref: str | None = None
    groundspeed_dataref: str | None = None
    idle_throttle: float | None = None
    taxi_throttle: float | None = None
    brake_released: float | None = None
    brake_stopped: float | None = None
    turn_input: float | None = None
    turn_hold_s: float | None = None

    @model_validator(mode="after")
    def complete_if_enabled(self) -> TaxiEnvelope:
        values = (
            self.route_id,
            self.maximum_speed_kt,
            self.maximum_heading_error_deg,
            self.maximum_lateral_error_m,
            self.maximum_turn_rate_deg_s,
            self.stopping_distance_m,
            self.abort_speed_kt,
            self.watchdog_s,
            self.target_distance_m,
            self.maximum_duration_s,
            self.throttle_dataref,
            self.throttle_readback_dataref,
            self.brake_dataref,
            self.brake_readback_dataref,
            self.latitude_dataref,
            self.longitude_dataref,
            self.heading_dataref,
            self.groundspeed_dataref,
            self.idle_throttle,
            self.taxi_throttle,
            self.brake_released,
            self.brake_stopped,
            self.turn_input,
            self.turn_hold_s,
        )
        if self.enabled and (self.approval_status != "approved" or any(v is None for v in values)):
            raise ValueError("Enabled G11 taxi scenario requires approved complete limits")
        numeric = tuple(value for value in values[1:] if isinstance(value, int | float))
        if self.enabled and any(value < 0.0 for value in numeric):
            raise ValueError("G11 numeric limits must be non-negative")
        if (
            self.enabled
            and self.maximum_speed_kt is not None
            and self.abort_speed_kt is not None
            and self.abort_speed_kt <= self.maximum_speed_kt
        ):
            raise ValueError("G11 abort speed must exceed maximum planned speed")
        return self


class GroundTestConfig(FrozenModel):
    schema_version: Literal["1.0"]
    profile_id: str
    version: str
    engineering_basis: tuple[str, ...] = ()
    g9: G9DiscreteConfig
    g10: G10ContinuousConfig
    g11: TaxiEnvelope

    @classmethod
    def load(cls, path: Path) -> GroundTestConfig:
        value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(value, dict):
            raise ValueError("Ground-test configuration must be a mapping")
        return cls.model_validate(value)


class G9Result(FrozenModel):
    initial_value: float
    changed_readback: float
    idempotent_readback: float
    restored_readback: float
    writes: int
    authority_released: bool


class G9DiscreteExecutor:
    def __init__(
        self,
        config: G9DiscreteConfig,
        authority: GroundControlAuthorityManager,
        safety: GroundWriteSafetySupervisor,
        gateway: ControlledWriteGateway,
        audit: JsonlWriteAudit,
    ) -> None:
        if not config.enabled or config.approval_status != "approved":
            raise ValueError("G9 discrete action is not enabled and approved")
        if gateway.manager_id != authority.manager_id:
            raise ValueError("Gateway and authority manager capability roots differ")
        self.config = config
        self.authority = authority
        self.safety = safety
        self.gateway = gateway
        self.audit = audit

    async def run(
        self,
        snapshot: AircraftStateSnapshot,
        authorization: GroundWriteAuthorization,
        scene: SceneBaseline,
        *,
        fingerprint_matches: bool,
        telemetry_healthy: bool = True,
        conflict_detected: bool = False,
    ) -> G9Result:
        behavior.frame(snapshot)
        behavior.phase("discrete_verification")
        rows = await self.gateway.read_datarefs((self.config.dataref,))
        initial = self._single_value(rows)
        target = (
            self.config.allowed_values[1]
            if self._close(initial, self.config.allowed_values[0])
            else self.config.allowed_values[0]
        )
        self.authority.request_lease(
            authorization,
            "G9",
            ttl_s=self.config.lease_ttl_s,
            max_writes=self.config.max_writes,
        )
        try:
            readbacks = []
            for attempt, requested in enumerate((target, target, initial), start=1):
                with behavior.span(
                    "discrete", self.config.semantic_action, origin="ground_test",
                    action_id=self.config.semantic_action, attempt=attempt, target=requested,
                    dataref=self.config.dataref, original=initial,
                ):
                    readbacks.append(
                        await self._write_and_verify(
                            snapshot, authorization, scene, initial, requested, fingerprint_matches,
                            telemetry_healthy, conflict_detected, restored=attempt == 3,
                        )
                    )
            changed, idempotent, restored = readbacks
        except Exception:
            await self._best_effort_restore(initial)
            raise
        self.authority.release()
        self._audit_release(snapshot, authorization, initial)
        return G9Result(
            initial_value=initial,
            changed_readback=changed,
            idempotent_readback=idempotent,
            restored_readback=restored,
            writes=3,
            authority_released=self.authority.state is GroundAuthorityState.RELEASED,
        )

    async def _write_and_verify(
        self,
        snapshot: AircraftStateSnapshot,
        authorization: GroundWriteAuthorization,
        scene: SceneBaseline,
        original: float,
        requested: float,
        fingerprint_matches: bool,
        telemetry_healthy: bool,
        conflict_detected: bool,
        *,
        restored: bool,
    ) -> float:
        self.authority.assert_watchdog()
        intent = WriteIntent(
            run_id=authorization.run_id,
            stage="G9",
            semantic_action=self.config.semantic_action,
            target=self.config.dataref,
            requested_values=(requested,),
            original_values=(original,),
            upstream_intent_id=str(uuid4()),
            telemetry_id=str(uuid4()),
            simulator_time_s=snapshot.simulator_time_s,
        )
        decision = self.safety.review(
            intent,
            snapshot,
            authorization,
            scene,
            fingerprint_matches=fingerprint_matches,
            telemetry_healthy=telemetry_healthy,
            conflict_detected=conflict_detected,
        )
        if not decision.allowed:
            self.authority.revoke("; ".join(decision.reasons))
            raise PermissionError(self.authority.reason)
        permit = self.authority.issue_permit(self.config.dataref, (requested,))
        await self.gateway.write_dref(permit, self.config.dataref, (requested,))
        rows = await self.gateway.read_datarefs((self.config.dataref,))
        actual = self._single_value(rows)
        behavior.point("detail", "readback", actual=actual)
        matched = self._close(actual, requested)
        self.audit.append(
            WriteAuditRecord(
                monotonic_s=time.monotonic(),
                run_id=authorization.run_id,
                stage="G9",
                semantic_action=self.config.semantic_action,
                target=self.config.dataref,
                original_values=(original,),
                requested_values=(requested,),
                actual_readback=(actual,),
                authority_state=self.authority.state,
                safety_allowed=True,
                safety_reasons=decision.reasons,
                sent=True,
                restored=restored and matched,
                released=False,
                upstream_intent_id=intent.upstream_intent_id,
                telemetry_id=intent.telemetry_id,
            )
        )
        if not matched:
            raise RuntimeError("XPC readback does not match the requested value")
        return actual

    async def _best_effort_restore(self, initial: float) -> None:
        if self.authority.state is not GroundAuthorityState.ACTIVE:
            return
        try:
            with behavior.span(
                "discrete", self.config.semantic_action, origin="safety_cleanup",
                target=initial, dataref=self.config.dataref,
            ):
                permit = self.authority.issue_permit(self.config.dataref, (initial,))
                await self.gateway.write_dref(permit, self.config.dataref, (initial,))
                actual = self._single_value(
                    await self.gateway.read_datarefs((self.config.dataref,))
                )
                behavior.point("detail", "readback", actual=actual)
                if not self._close(actual, initial):
                    raise RuntimeError("Emergency restoration readback mismatch")
                self.authority.release()
        except Exception as exc:
            self.authority.fault(f"Unable to verify restoration: {exc}")

    def _audit_release(
        self,
        snapshot: AircraftStateSnapshot,
        authorization: GroundWriteAuthorization,
        initial: float,
    ) -> None:
        self.audit.append(
            WriteAuditRecord(
                monotonic_s=time.monotonic(),
                run_id=authorization.run_id,
                stage="G9",
                semantic_action="authority.release",
                target=self.config.dataref,
                original_values=(initial,),
                requested_values=(initial,),
                actual_readback=(initial,),
                authority_state=self.authority.state,
                safety_allowed=True,
                sent=False,
                restored=True,
                released=True,
                upstream_intent_id=str(uuid4()),
                telemetry_id=str(uuid4()),
            )
        )

    def _close(self, actual: float, expected: float) -> bool:
        return math.isclose(actual, expected, abs_tol=self.config.tolerance)

    @staticmethod
    def _single_value(rows: tuple[tuple[float, ...], ...]) -> float:
        if len(rows) != 1 or len(rows[0]) != 1 or not math.isfinite(rows[0][0]):
            raise RuntimeError("Expected one finite scalar XPC readback")
        return rows[0][0]


class SequencePoint(FrozenModel):
    phase: Literal["step", "ramp", "hold", "neutral"]
    value: float
    duration_s: float = Field(ge=0.0)


class AxisTestResult(FrozenModel):
    axis: str
    initial_value: float
    readbacks: tuple[float, ...]
    restored_value: float
    writes: int


class G10Result(FrozenModel):
    axes: tuple[AxisTestResult, ...]
    writes: int
    authority_released: bool


class G10ContinuousExecutor:
    """Executes one approved CTRL axis at a time and verifies DataRef readback/neutral."""

    def __init__(
        self,
        config: G10ContinuousConfig,
        authority: GroundControlAuthorityManager,
        safety: GroundWriteSafetySupervisor,
        gateway: ControlledWriteGateway,
        audit: JsonlWriteAudit,
        snapshot_reader: Callable[[], Awaitable[AircraftStateSnapshot]],
    ) -> None:
        if not config.enabled or config.approval_status != "approved":
            raise ValueError("G10 continuous control is not enabled and approved")
        if gateway.manager_id != authority.manager_id:
            raise ValueError("Gateway and authority manager capability roots differ")
        self.config = config
        self.authority = authority
        self.safety = safety
        self.gateway = gateway
        self.audit = audit
        self.snapshot_reader = snapshot_reader

    async def run(
        self,
        authorization: GroundWriteAuthorization,
        scene: SceneBaseline,
        *,
        fingerprint_matches: bool,
    ) -> G10Result:
        enabled = [(name, axis) for name, axis in self.config.axes.items() if axis.enabled]
        max_writes = len(enabled) * 4 + 1
        self.authority.request_lease(
            authorization,
            "G10",
            ttl_s=min(30.0, sum(self._axis_duration(axis) for _, axis in enabled) + 10.0),
            max_writes=max_writes,
        )
        results: list[AxisTestResult] = []
        total_writes = 0
        active_axis: AxisEnvelope | None = None
        try:
            for name, axis in enabled:
                active_axis = axis
                behavior.phase(name)
                result = await self._run_axis(name, axis, authorization, scene, fingerprint_matches)
                results.append(result)
                total_writes += result.writes
            self.authority.release()
        except Exception:
            if active_axis is not None:
                await self._best_effort_neutral(active_axis)
            raise
        return G10Result(
            axes=tuple(results),
            writes=total_writes,
            authority_released=self.authority.state is GroundAuthorityState.RELEASED,
        )

    async def _run_axis(
        self,
        name: Literal["pitch", "roll", "yaw"],
        axis: AxisEnvelope,
        authorization: GroundWriteAuthorization,
        scene: SceneBaseline,
        fingerprint_matches: bool,
    ) -> AxisTestResult:
        assert axis.readback_dataref is not None
        assert axis.neutral is not None
        assert axis.deadband is not None
        initial = G9DiscreteExecutor._single_value(
            await self.gateway.read_datarefs((axis.readback_dataref,))
        )
        if abs(initial - axis.neutral) > axis.deadband:
            raise PermissionError(f"G10 {name} axis is not neutral before control acquisition")
        readbacks: list[float] = []
        for point in ContinuousAxisSequencer.build(axis):
            if point.duration_s:
                await asyncio.sleep(point.duration_s)
            snapshot = await self.snapshot_reader()
            behavior.frame(snapshot)
            with behavior.span(
                "continuous", f"axis.{name}", origin="ground_test",
                axis_phase=point.phase, scheduled_hold_s=point.duration_s,
                aircraft_state=snapshot.signals, **{name: point.value},
            ):
                actual = await self._write_axis_point(
                    name,
                    axis,
                    point,
                    initial,
                    snapshot,
                    authorization,
                    scene,
                    fingerprint_matches,
                )
            readbacks.append(actual)
        assert axis.tolerance is not None
        if not math.isclose(readbacks[-1], axis.neutral, abs_tol=axis.tolerance):
            raise RuntimeError(f"G10 {name} axis did not return to neutral")
        return AxisTestResult(
            axis=name,
            initial_value=initial,
            readbacks=tuple(readbacks),
            restored_value=readbacks[-1],
            writes=4,
        )

    async def _write_axis_point(
        self,
        name: Literal["pitch", "roll", "yaw"],
        axis: AxisEnvelope,
        point: SequencePoint,
        original: float,
        snapshot: AircraftStateSnapshot,
        authorization: GroundWriteAuthorization,
        scene: SceneBaseline,
        fingerprint_matches: bool,
    ) -> float:
        assert axis.dataref is not None
        assert axis.readback_dataref is not None
        assert axis.ctrl_index is not None
        assert axis.minimum is not None and axis.maximum is not None
        action = f"control.{name}.set"
        intent = WriteIntent(
            run_id=authorization.run_id,
            stage="G10",
            semantic_action=action,
            target=axis.dataref,
            requested_values=(point.value,),
            original_values=(original,),
            upstream_intent_id=str(uuid4()),
            telemetry_id=str(uuid4()),
            simulator_time_s=snapshot.simulator_time_s,
        )
        decision = self.safety.review(
            intent,
            snapshot,
            authorization,
            scene,
            fingerprint_matches=fingerprint_matches,
            telemetry_healthy=True,
            conflict_detected=False,
            controlled_axis=name,
        )
        if not decision.allowed:
            self.authority.revoke("; ".join(decision.reasons))
            raise PermissionError(self.authority.reason)
        controls = self._controls(axis.ctrl_index, point.value)
        permit = self.authority.issue_permit(axis.dataref, controls)
        await self.gateway.write_controls(permit, controls)
        actual = G9DiscreteExecutor._single_value(
            await self.gateway.read_datarefs((axis.readback_dataref,))
        )
        behavior.point("detail", "readback", **{f"readback_{name}": actual})
        assert axis.tolerance is not None
        matched = math.isclose(actual, point.value, abs_tol=axis.tolerance)
        self.audit.append(
            WriteAuditRecord(
                monotonic_s=time.monotonic(),
                run_id=authorization.run_id,
                stage="G10",
                semantic_action=action,
                target=axis.dataref,
                original_values=(original,),
                requested_values=(point.value,),
                actual_readback=(actual,),
                authority_state=self.authority.state,
                safety_allowed=True,
                sent=True,
                restored=point.phase == "neutral" and matched,
                upstream_intent_id=intent.upstream_intent_id,
                telemetry_id=intent.telemetry_id,
            )
        )
        if not matched:
            raise RuntimeError(f"G10 {name} readback mismatch during {point.phase}")
        return actual

    async def _best_effort_neutral(self, axis: AxisEnvelope) -> None:
        if self.authority.state is not GroundAuthorityState.ACTIVE:
            return
        assert axis.dataref is not None and axis.ctrl_index is not None
        assert axis.neutral is not None
        assert axis.readback_dataref is not None and axis.tolerance is not None
        try:
            controls = self._controls(axis.ctrl_index, axis.neutral)
            permit = self.authority.issue_permit(axis.dataref, controls)
            await self.gateway.write_controls(permit, controls)
            actual = G9DiscreteExecutor._single_value(
                await self.gateway.read_datarefs((axis.readback_dataref,))
            )
            if not math.isclose(actual, axis.neutral, abs_tol=axis.tolerance):
                raise RuntimeError("emergency neutral readback mismatch")
            self.authority.release()
        except Exception as exc:
            self.authority.fault(f"Unable to neutralize G10 axis: {exc}")

    @staticmethod
    def _controls(index: int, value: float) -> tuple[float, ...]:
        return tuple([-998.0] * index + [value])

    @staticmethod
    def _axis_duration(axis: AxisEnvelope) -> float:
        assert axis.step is not None and axis.max_rate_per_s is not None
        assert axis.hold_s is not None
        return abs(axis.step) * 1.5 / axis.max_rate_per_s + axis.hold_s


class ContinuousAxisSequencer:
    """Builds an approved single-axis test sequence; it does not itself access XPC."""

    @staticmethod
    def build(envelope: AxisEnvelope) -> tuple[SequencePoint, ...]:
        if not envelope.enabled or envelope.approval_status != "approved":
            raise PermissionError("G10 axis envelope is not approved")
        assert envelope.neutral is not None
        assert envelope.step is not None
        assert envelope.minimum is not None
        assert envelope.maximum is not None
        assert envelope.max_rate_per_s is not None
        assert envelope.hold_s is not None
        target = envelope.neutral + envelope.step
        if not envelope.minimum <= target <= envelope.maximum:
            raise ValueError("G10 step target is outside the approved envelope")
        half_target = envelope.neutral + envelope.step / 2.0
        half_ramp_s = abs(envelope.step / 2.0) / envelope.max_rate_per_s
        neutral_ramp_s = abs(envelope.step) / envelope.max_rate_per_s
        return (
            SequencePoint(phase="step", value=half_target, duration_s=0.0),
            SequencePoint(phase="ramp", value=target, duration_s=half_ramp_s),
            SequencePoint(phase="hold", value=target, duration_s=envelope.hold_s),
            SequencePoint(phase="neutral", value=envelope.neutral, duration_s=neutral_ramp_s),
        )


class TaxiState(StrEnum):
    WAITING = "WAITING"
    READY = "READY"
    MOVING = "MOVING"
    TURNING = "TURNING"
    BRAKING = "BRAKING"
    STOPPED = "STOPPED"
    ABORTING = "ABORTING"
    RELEASED = "RELEASED"


class TaxiStateMachine:
    """Fail-closed G11 sequencing shell, disabled until an approved taxi envelope exists."""

    _allowed = {
        TaxiState.WAITING: {TaxiState.READY},
        TaxiState.READY: {TaxiState.MOVING, TaxiState.ABORTING},
        TaxiState.MOVING: {TaxiState.TURNING, TaxiState.BRAKING, TaxiState.ABORTING},
        TaxiState.TURNING: {TaxiState.MOVING, TaxiState.BRAKING, TaxiState.ABORTING},
        TaxiState.BRAKING: {TaxiState.STOPPED, TaxiState.ABORTING},
        TaxiState.STOPPED: {TaxiState.RELEASED},
        TaxiState.ABORTING: {TaxiState.STOPPED},
        TaxiState.RELEASED: set(),
    }

    def __init__(self, envelope: TaxiEnvelope) -> None:
        if not envelope.enabled or envelope.approval_status != "approved":
            raise PermissionError("G11 taxi envelope is not approved")
        self.envelope = envelope
        self.state = TaxiState.WAITING

    def transition(self, target: TaxiState) -> None:
        if target not in self._allowed[self.state]:
            raise ValueError(f"Unsafe G11 transition: {self.state} -> {target}")
        behavior.point(
            "cognition", "taxi.transition", source="ground_test_state_machine",
            previous_state=self.state, decision=target,
        )
        self.state = target
        behavior.phase(target.value)

    def limits_exceeded(
        self,
        *,
        speed_kt: float,
        heading_error_deg: float,
        lateral_error_m: float,
        turn_rate_deg_s: float,
    ) -> bool:
        values = (speed_kt, heading_error_deg, lateral_error_m, turn_rate_deg_s)
        if any(not math.isfinite(value) for value in values):
            return True
        assert self.envelope.maximum_speed_kt is not None
        assert self.envelope.maximum_heading_error_deg is not None
        assert self.envelope.maximum_lateral_error_m is not None
        assert self.envelope.maximum_turn_rate_deg_s is not None
        return (
            speed_kt > self.envelope.maximum_speed_kt
            or abs(heading_error_deg) > self.envelope.maximum_heading_error_deg
            or abs(lateral_error_m) > self.envelope.maximum_lateral_error_m
            or abs(turn_rate_deg_s) > self.envelope.maximum_turn_rate_deg_s
        )


class G11Result(FrozenModel):
    distance_m: float
    maximum_speed_kt: float
    maximum_heading_error_deg: float
    maximum_lateral_error_m: float
    stopped: bool
    writes: int
    authority_released: bool


class G11TaxiExecutor:
    """Bounded apron taxi with a small yaw input and mandatory verified stop."""

    def __init__(
        self,
        envelope: TaxiEnvelope,
        authority: GroundControlAuthorityManager,
        gateway: ControlledWriteGateway,
        audit: JsonlWriteAudit,
        snapshot_reader: Callable[[], Awaitable[AircraftStateSnapshot]],
    ) -> None:
        if not envelope.enabled or envelope.approval_status != "approved":
            raise ValueError("G11 taxi scenario is not enabled and approved")
        if gateway.manager_id != authority.manager_id:
            raise ValueError("Gateway and authority manager capability roots differ")
        self.envelope = envelope
        self.authority = authority
        self.gateway = gateway
        self.audit = audit
        self.snapshot_reader = snapshot_reader
        self.machine = TaxiStateMachine(envelope)
        self._writes = 0

    async def run(
        self,
        authorization: GroundWriteAuthorization,
        scene: SceneBaseline,
        *,
        fingerprint_matches: bool,
    ) -> G11Result:
        if not authorization.valid or "G11" not in authorization.allowed_stages:
            raise PermissionError("G11 authorization is invalid")
        if not scene.all_confirmed or not fingerprint_matches:
            raise PermissionError("G11 scene or session fingerprint is invalid")
        initial = await self.snapshot_reader()
        behavior.frame(initial)
        self._assert_initial(initial, authorization)
        assert self.envelope.maximum_duration_s is not None
        self.authority.request_lease(
            authorization,
            "G11",
            ttl_s=min(30.0, self.envelope.maximum_duration_s + 10.0),
            max_writes=12,
        )
        self.machine.transition(TaxiState.READY)
        start_position = self._position(initial)
        start_heading = self._number(initial, "navigation.heading_deg")
        maximum_speed = 0.0
        maximum_heading_error = 0.0
        maximum_lateral_error = 0.0
        yaw_active = False
        yaw_started = 0.0
        last_snapshot = initial
        last_heading = start_heading
        try:
            await self._set_brake(self._required("brake_released"), initial, authorization)
            await self._set_throttle(self._required("taxi_throttle") / 2.0, initial, authorization)
            await asyncio.sleep(0.5)
            snapshot = await self.snapshot_reader()
            behavior.frame(snapshot)
            await self._set_throttle(self._required("taxi_throttle"), snapshot, authorization)
            self.machine.transition(TaxiState.MOVING)
            started = time.monotonic()
            while True:
                await asyncio.sleep(0.1)
                snapshot = await self.snapshot_reader()
                behavior.frame(snapshot)
                distance, lateral = self._displacement(
                    start_position, self._position(snapshot), start_heading
                )
                speed = self._number(snapshot, "ground.speed_mps") * 1.9438444924406
                heading = self._number(snapshot, "navigation.heading_deg")
                heading_error = abs(self._angle_delta(heading, start_heading))
                sim_delta = self._sim_delta(snapshot, last_snapshot)
                turn_rate = abs(self._angle_delta(heading, last_heading)) / sim_delta
                behavior.point(
                    "continuous", "taxi.sample", origin="ground_test",
                    aircraft_state=snapshot.signals,
                    readback_yaw=snapshot.signals.get("pilot_input.yaw"),
                    readback_throttle=snapshot.signals.get("engine.throttle_ratio"),
                )
                self._assert_envelope(
                    snapshot,
                    authorization,
                    speed,
                    heading_error,
                    abs(lateral),
                    turn_rate,
                    yaw_active=yaw_active,
                )
                maximum_speed = max(maximum_speed, speed)
                maximum_heading_error = max(maximum_heading_error, heading_error)
                maximum_lateral_error = max(maximum_lateral_error, abs(lateral))
                if (
                    not yaw_active
                    and yaw_started == 0.0
                    and distance >= self._required("target_distance_m") / 3.0
                ):
                    await self._set_yaw(self._required("turn_input"), snapshot, authorization)
                    yaw_active = True
                    yaw_started = time.monotonic()
                    self.machine.transition(TaxiState.TURNING)
                elif yaw_active and time.monotonic() - yaw_started >= self._required("turn_hold_s"):
                    await self._set_yaw(0.0, snapshot, authorization)
                    yaw_active = False
                    self.machine.transition(TaxiState.MOVING)
                if distance >= self._required("target_distance_m"):
                    break
                if time.monotonic() - started > self.envelope.maximum_duration_s:
                    raise TimeoutError("G11 taxi target was not reached within approved duration")
                last_snapshot = snapshot
                last_heading = heading
            await self._set_throttle(self._required("idle_throttle"), snapshot, authorization)
            if yaw_active:
                await self._set_yaw(0.0, snapshot, authorization)
            await self._set_brake(self._required("brake_stopped"), snapshot, authorization)
            self.machine.transition(TaxiState.BRAKING)
            stopped, final, stopping_distance = await self._wait_for_stop(snapshot)
            if not stopped or stopping_distance > self._required("stopping_distance_m"):
                raise RuntimeError("G11 could not verify stopping within the approved distance")
            self.machine.transition(TaxiState.STOPPED)
            self.authority.release()
            self.machine.transition(TaxiState.RELEASED)
            final_distance, _ = self._displacement(
                start_position, self._position(final), start_heading
            )
            return G11Result(
                distance_m=final_distance,
                maximum_speed_kt=maximum_speed,
                maximum_heading_error_deg=maximum_heading_error,
                maximum_lateral_error_m=maximum_lateral_error,
                stopped=True,
                writes=self._writes,
                authority_released=self.authority.state is GroundAuthorityState.RELEASED,
            )
        except Exception:
            await self._abort(authorization, last_snapshot)
            raise

    async def recover_safe_stop(
        self, authorization: GroundWriteAuthorization
    ) -> dict[str, float | bool]:
        """Emergency-only recovery after a failed G11 process; never resumes the scenario."""
        if not authorization.valid or "G11" not in authorization.allowed_stages:
            raise PermissionError("G11 recovery authorization is invalid")
        throttle_target = self._text("throttle_dataref")
        throttle_readback = self._text("throttle_readback_dataref")
        brake_target = self._text("brake_dataref")
        brake_readback = self._text("brake_readback_dataref")
        throttle = await self._read_xpc_value(throttle_readback)
        brake = await self._read_xpc_value(brake_readback)
        self.authority.request_lease(
            authorization,
            "G11",
            ttl_s=5.0,
            max_writes=2,
        )
        try:
            await self._set_dref(
                "emergency.throttle.idle",
                throttle_target,
                throttle_readback,
                self._required("idle_throttle"),
                throttle,
                authorization,
            )
            await self._set_dref(
                "emergency.brake.set",
                brake_target,
                brake_readback,
                self._required("brake_stopped"),
                brake,
                authorization,
            )
            speed = await self._read_xpc_value(self._text("groundspeed_dataref"))
            if speed > 0.05:
                raise RuntimeError("G11 recovery cannot verify a stationary aircraft")
            self.authority.release()
            return {
                "throttle": await self._read_xpc_value(throttle_readback),
                "parking_brake": await self._read_xpc_value(brake_readback),
                "groundspeed_mps": speed,
                "authority_released": True,
            }
        except Exception as exc:
            self.authority.fault(f"G11 emergency recovery failed: {exc}")
            raise

    def _assert_initial(
        self, snapshot: AircraftStateSnapshot, authorization: GroundWriteAuthorization
    ) -> None:
        self._assert_fresh_identity(snapshot, authorization)
        if snapshot.signals.get("engine.running") is not True:
            raise PermissionError("G11 requires the engine-running checkpoint")
        if self._number(snapshot, "ground.speed_mps") > 0.05:
            raise PermissionError("G11 requires a stationary initial state")
        if self._number(snapshot, "controls.parking_brake_ratio") < 0.95:
            raise PermissionError("G11 requires the parking brake set initially")
        if snapshot.signals.get("automation.autopilot_engaged") is not False:
            raise PermissionError("G11 requires autopilot disengaged")
        if any(
            abs(self._number(snapshot, f"pilot_input.{axis}")) > 0.05
            for axis in ("pitch", "roll", "yaw")
        ):
            raise PermissionError("G11 requires neutral physical controls")

    def _assert_envelope(
        self,
        snapshot: AircraftStateSnapshot,
        authorization: GroundWriteAuthorization,
        speed_kt: float,
        heading_error_deg: float,
        lateral_error_m: float,
        turn_rate_deg_s: float,
        *,
        yaw_active: bool,
    ) -> None:
        self._assert_fresh_identity(snapshot, authorization)
        if snapshot.signals.get("engine.running") is not True:
            raise RuntimeError("Engine stopped during G11")
        if snapshot.signals.get("automation.autopilot_engaged") is not False:
            raise RuntimeError("Autopilot engaged during G11")
        assert self.envelope.maximum_speed_kt is not None
        assert self.envelope.maximum_heading_error_deg is not None
        assert self.envelope.maximum_lateral_error_m is not None
        assert self.envelope.maximum_turn_rate_deg_s is not None
        if (
            speed_kt > self.envelope.maximum_speed_kt
            or heading_error_deg > self.envelope.maximum_heading_error_deg
            or lateral_error_m > self.envelope.maximum_lateral_error_m
            or turn_rate_deg_s > self.envelope.maximum_turn_rate_deg_s
        ):
            raise RuntimeError("G11 taxi envelope exceeded")
        excluded = {"yaw"} if yaw_active else set()
        if any(
            abs(self._number(snapshot, f"pilot_input.{axis}")) > 0.05
            for axis in {"pitch", "roll", "yaw"} - excluded
        ):
            raise RuntimeError("Physical control conflict during G11")

    def _assert_fresh_identity(
        self, snapshot: AircraftStateSnapshot, authorization: GroundWriteAuthorization
    ) -> None:
        age = (datetime.now(UTC) - snapshot.timestamp).total_seconds()
        if age > 1.0 or snapshot.stale_signals:
            raise RuntimeError("G11 aircraft state is stale")
        if snapshot.aircraft_id != authorization.aircraft_id:
            raise RuntimeError("G11 aircraft identity changed")

    async def _set_throttle(
        self, value: float, snapshot: AircraftStateSnapshot, authorization: GroundWriteAuthorization
    ) -> None:
        await self._set_dref(
            "control.throttle.set",
            self._text("throttle_dataref"),
            self._text("throttle_readback_dataref"),
            value,
            self._number(snapshot, "engine.throttle_ratio"),
            authorization,
        )

    async def _set_brake(
        self, value: float, snapshot: AircraftStateSnapshot, authorization: GroundWriteAuthorization
    ) -> None:
        await self._set_dref(
            "control.brake.set",
            self._text("brake_dataref"),
            self._text("brake_readback_dataref"),
            value,
            self._number(snapshot, "controls.parking_brake_ratio"),
            authorization,
        )

    async def _set_dref(
        self,
        action: str,
        target: str,
        readback_target: str,
        value: float,
        original: float,
        authorization: GroundWriteAuthorization,
    ) -> None:
        origin = "safety_cleanup" if self.machine.state is TaxiState.ABORTING else "ground_test"
        category = "continuous" if action == "control.throttle.set" else "discrete"
        with behavior.span(category, action, origin=origin, target=value, dataref=target):
            permit = self.authority.issue_permit(target, (value,))
            await self.gateway.write_dref(permit, target, (value,))
            actual = await self._read_xpc_value(readback_target)
            if category == "continuous":
                behavior.annotation(throttle=value)
                behavior.point("detail", "readback", readback_throttle=actual)
            else:
                behavior.point("detail", "readback", actual=actual)
            matched = math.isclose(actual, value, abs_tol=0.02)
            self._record(action, target, original, value, actual, authorization, matched)
            if not matched:
                raise RuntimeError(f"G11 {action} readback mismatch")
            self._writes += 1

    async def _set_yaw(
        self, value: float, snapshot: AircraftStateSnapshot, authorization: GroundWriteAuthorization
    ) -> None:
        origin = "safety_cleanup" if self.machine.state is TaxiState.ABORTING else "ground_test"
        with behavior.span("continuous", "control.yaw.set", origin=origin, yaw=value):
            controls = (-998.0, -998.0, value)
            permit = self.authority.issue_permit("CTRL:0", controls)
            await self.gateway.write_controls(permit, controls)
            actual = await self._read_xpc_value("sim/joystick/yoke_heading_ratio")
            behavior.point("detail", "readback", readback_yaw=actual)
            matched = math.isclose(actual, value, abs_tol=0.02)
            self._record(
                "control.yaw.set",
                "CTRL:0",
                self._number(snapshot, "pilot_input.yaw"),
                value,
                actual,
                authorization,
                matched,
            )
            if not matched:
                raise RuntimeError("G11 yaw readback mismatch")
            self._writes += 1

    def _record(
        self,
        action: str,
        target: str,
        original: float,
        requested: float,
        actual: float,
        authorization: GroundWriteAuthorization,
        matched: bool,
    ) -> None:
        self.audit.append(
            WriteAuditRecord(
                monotonic_s=time.monotonic(),
                run_id=authorization.run_id,
                stage="G11",
                semantic_action=action,
                target=target,
                original_values=(original,),
                requested_values=(requested,),
                actual_readback=(actual,),
                authority_state=self.authority.state,
                safety_allowed=True,
                sent=True,
                restored=matched and requested in {0.0, 1.0},
                upstream_intent_id=str(uuid4()),
                telemetry_id=str(uuid4()),
            )
        )

    async def _wait_for_stop(
        self, braking_snapshot: AircraftStateSnapshot
    ) -> tuple[bool, AircraftStateSnapshot, float]:
        start = self._position(braking_snapshot)
        assert self.envelope.watchdog_s is not None
        deadline = time.monotonic() + max(3.0, self.envelope.watchdog_s * 3.0)
        latest = braking_snapshot
        while time.monotonic() <= deadline:
            await asyncio.sleep(0.1)
            latest = await self.snapshot_reader()
            behavior.frame(latest)
            if self._number(latest, "ground.speed_mps") <= 0.05:
                distance, _ = self._displacement(start, self._position(latest), 0.0)
                return True, latest, distance
        distance, _ = self._displacement(start, self._position(latest), 0.0)
        return False, latest, distance

    async def _abort(
        self, authorization: GroundWriteAuthorization, snapshot: AircraftStateSnapshot
    ) -> None:
        if self.authority.state is not GroundAuthorityState.ACTIVE:
            return
        self.machine.state = TaxiState.ABORTING
        behavior.phase(TaxiState.ABORTING.value)
        try:
            await self._set_throttle(self._required("idle_throttle"), snapshot, authorization)
            await self._set_yaw(0.0, snapshot, authorization)
            await self._set_brake(self._required("brake_stopped"), snapshot, authorization)
            stopped, _, _ = await self._wait_for_stop(snapshot)
            if not stopped:
                raise RuntimeError("abort did not reach a verified stop")
            self.authority.release()
            self.machine.state = TaxiState.RELEASED
        except Exception as exc:
            self.authority.fault(f"G11 abort failed: {exc}")

    @staticmethod
    def _number(snapshot: AircraftStateSnapshot, signal: str) -> float:
        value = snapshot.signals.get(signal)
        if not isinstance(value, int | float) or not math.isfinite(float(value)):
            raise RuntimeError(f"Missing finite G11 signal: {signal}")
        return float(value)

    def _required(self, field: str) -> float:
        value = getattr(self.envelope, field)
        if not isinstance(value, int | float):
            raise RuntimeError(f"Missing G11 numeric configuration: {field}")
        return float(value)

    def _text(self, field: str) -> str:
        value = getattr(self.envelope, field)
        if not isinstance(value, str) or not value:
            raise RuntimeError(f"Missing G11 target configuration: {field}")
        return value

    async def _read_xpc_value(self, dataref: str, index: int = 0) -> float:
        rows = await self.gateway.read_datarefs((dataref,))
        if len(rows) != 1 or index >= len(rows[0]) or not math.isfinite(rows[0][index]):
            raise RuntimeError(f"Missing finite XPC readback for {dataref}[{index}]")
        return rows[0][index]

    @staticmethod
    def _position(snapshot: AircraftStateSnapshot) -> tuple[float, float]:
        return (
            G11TaxiExecutor._number(snapshot, "position.latitude_deg"),
            G11TaxiExecutor._number(snapshot, "position.longitude_deg"),
        )

    @staticmethod
    def _displacement(
        start: tuple[float, float], current: tuple[float, float], heading_deg: float
    ) -> tuple[float, float]:
        north = (current[0] - start[0]) * 111_111.0
        east = (current[1] - start[1]) * 111_111.0 * math.cos(math.radians(start[0]))
        heading = math.radians(heading_deg)
        lateral = -north * math.sin(heading) + east * math.cos(heading)
        return math.hypot(north, east), lateral

    @staticmethod
    def _angle_delta(value: float, reference: float) -> float:
        return (value - reference + 180.0) % 360.0 - 180.0

    @staticmethod
    def _sim_delta(current: AircraftStateSnapshot, previous: AircraftStateSnapshot) -> float:
        if current.simulator_time_s is None or previous.simulator_time_s is None:
            return 0.1
        return max(0.001, current.simulator_time_s - previous.simulator_time_s)
