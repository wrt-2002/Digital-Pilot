from __future__ import annotations

import asyncio
import math
import socket
import struct
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal, Protocol
from uuid import uuid4

from pydantic import Field

from digital_pilot import behavior
from digital_pilot.provenance import GroundWriteAuthorization, SceneBaseline
from digital_pilot.settings import get_settings
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway, XpcConnectionError
from digital_pilot.types import AircraftStateSnapshot, FrozenModel


class GroundAuthorityState(StrEnum):
    OBSERVE_ONLY = "OBSERVE_ONLY"
    REQUESTED = "REQUESTED"
    ACTIVE = "ACTIVE"
    RELEASING = "RELEASING"
    RELEASED = "RELEASED"
    REVOKED = "REVOKED"
    FAULTED = "FAULTED"
    EMERGENCY_STOPPED = "EMERGENCY_STOPPED"


class WriteIntent(FrozenModel):
    run_id: str
    stage: Literal["G9", "G10", "G11"]
    semantic_action: str
    target: str
    requested_values: tuple[float, ...]
    original_values: tuple[float, ...]
    upstream_intent_id: str
    telemetry_id: str
    simulator_time_s: float | None = None


class WriteDecision(FrozenModel):
    allowed: bool
    reasons: tuple[str, ...] = ()
    limited_values: tuple[float, ...] = ()


class WriteAuditRecord(FrozenModel):
    monotonic_s: float
    wall_time: datetime = Field(default_factory=lambda: datetime.now(UTC))
    run_id: str
    stage: str
    semantic_action: str
    target: str
    original_values: tuple[float, ...]
    requested_values: tuple[float, ...]
    actual_readback: tuple[float, ...] | None = None
    authority_state: GroundAuthorityState
    safety_allowed: bool
    safety_reasons: tuple[str, ...] = ()
    sent: bool = False
    restored: bool = False
    released: bool = False
    upstream_intent_id: str
    telemetry_id: str


class JsonlWriteAudit:
    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, record: WriteAuditRecord) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(record.model_dump_json() + "\n")
            stream.flush()


@dataclass(frozen=True)
class GroundLease:
    lease_id: str
    manager_id: str
    run_id: str
    stage: Literal["G9", "G10", "G11"]
    expires_monotonic_s: float
    max_writes: int


@dataclass
class WritePermit:
    permit_id: str
    lease_id: str
    manager_id: str
    run_id: str
    stage: Literal["G9", "G10", "G11"]
    target: str
    values: tuple[float, ...]
    expires_monotonic_s: float
    _used: bool = field(default=False, init=False, repr=False)

    def consume(self, target: str, values: tuple[float, ...], manager_id: str) -> None:
        if self._used:
            raise PermissionError("Write permit has already been consumed")
        if time.monotonic() > self.expires_monotonic_s:
            raise PermissionError("Write permit expired")
        if manager_id != self.manager_id or target != self.target or values != self.values:
            raise PermissionError("Write permit does not match the requested operation")
        self._used = True


class GroundControlAuthorityManager:
    def __init__(self) -> None:
        self.manager_id = str(uuid4())
        self.state = GroundAuthorityState.OBSERVE_ONLY
        self.reason: str | None = None
        self._lease: GroundLease | None = None
        self._issued_writes = 0

    def request_lease(
        self,
        authorization: GroundWriteAuthorization,
        stage: Literal["G9", "G10", "G11"],
        *,
        ttl_s: float,
        max_writes: int,
    ) -> GroundLease:
        if self.state is not GroundAuthorityState.OBSERVE_ONLY:
            raise PermissionError(f"Authority is not available from state {self.state}")
        self.state = GroundAuthorityState.REQUESTED
        if not authorization.valid or stage not in authorization.allowed_stages:
            self.revoke("authorization is invalid or does not cover the stage")
            raise PermissionError(self.reason)
        if not 0.0 < ttl_s <= 30.0 or not 1 <= max_writes <= 100:
            self.revoke("lease limits are invalid")
            raise ValueError(self.reason)
        lease = GroundLease(
            lease_id=str(uuid4()),
            manager_id=self.manager_id,
            run_id=authorization.run_id,
            stage=stage,
            expires_monotonic_s=time.monotonic() + ttl_s,
            max_writes=max_writes,
        )
        self._lease = lease
        self._issued_writes = 0
        self.state = GroundAuthorityState.ACTIVE
        return lease

    def issue_permit(self, target: str, values: tuple[float, ...]) -> WritePermit:
        lease = self._require_active_lease()
        if self._issued_writes >= lease.max_writes:
            self.revoke("lease write count exhausted")
            raise PermissionError(self.reason)
        if not target or not values or any(not math.isfinite(item) for item in values):
            raise ValueError("Write target and values must be finite and non-empty")
        self._issued_writes += 1
        return WritePermit(
            permit_id=str(uuid4()),
            lease_id=lease.lease_id,
            manager_id=self.manager_id,
            run_id=lease.run_id,
            stage=lease.stage,
            target=target,
            values=values,
            expires_monotonic_s=lease.expires_monotonic_s,
        )

    def assert_watchdog(self) -> None:
        self._require_active_lease()

    def release(self) -> None:
        self._require_active_lease()
        self.state = GroundAuthorityState.RELEASING
        self._lease = None
        self.state = GroundAuthorityState.RELEASED

    def revoke(self, reason: str) -> None:
        self._lease = None
        self.state = GroundAuthorityState.REVOKED
        self.reason = reason

    def fault(self, reason: str) -> None:
        self._lease = None
        self.state = GroundAuthorityState.FAULTED
        self.reason = reason

    def emergency_stop(self, reason: str) -> None:
        self._lease = None
        self.state = GroundAuthorityState.EMERGENCY_STOPPED
        self.reason = reason

    def _require_active_lease(self) -> GroundLease:
        lease = self._lease
        if self.state is not GroundAuthorityState.ACTIVE or lease is None:
            raise PermissionError("No active ground-control lease")
        if time.monotonic() > lease.expires_monotonic_s:
            self.revoke("ground-control watchdog expired")
            raise PermissionError(self.reason)
        return lease


class GroundWriteSafetySupervisor:
    def __init__(
        self,
        whitelist: dict[str, str],
        value_limits: dict[str, tuple[float, float]],
        *,
        max_snapshot_age_s: float = 1.0,
    ) -> None:
        self.whitelist = dict(whitelist)
        self.value_limits = dict(value_limits)
        self.max_snapshot_age_s = max_snapshot_age_s

    def review(
        self,
        intent: WriteIntent,
        snapshot: AircraftStateSnapshot,
        authorization: GroundWriteAuthorization,
        scene: SceneBaseline,
        *,
        fingerprint_matches: bool,
        telemetry_healthy: bool,
        conflict_detected: bool,
        controlled_axis: Literal["pitch", "roll", "yaw"] | None = None,
    ) -> WriteDecision:
        reasons: list[str] = []
        if not authorization.valid or authorization.run_id != intent.run_id:
            reasons.append("invalid RUN_ID-bound authorization")
        if intent.stage not in authorization.allowed_stages:
            reasons.append("stage is not authorized")
        if not scene.all_confirmed:
            reasons.append("manual isolated-scene checklist is incomplete")
        if not fingerprint_matches:
            reasons.append("session fingerprint changed")
        if not telemetry_healthy:
            reasons.append("write evidence telemetry is unavailable")
        if conflict_detected:
            reasons.append("mutual-control conflict detected")
        age_s = (datetime.now(UTC) - snapshot.timestamp).total_seconds()
        if age_s > self.max_snapshot_age_s or snapshot.stale_signals:
            reasons.append("aircraft state is stale")
        if snapshot.aircraft_id != authorization.aircraft_id:
            reasons.append("aircraft identity changed")
        ground_speed = snapshot.signals.get("ground.speed_mps")
        parking_brake = snapshot.signals.get("controls.parking_brake_ratio")
        autopilot = snapshot.signals.get("automation.autopilot_engaged")
        physical_inputs = {
            axis: snapshot.signals.get(f"pilot_input.{axis}")
            for axis in ("pitch", "roll", "yaw")
            if axis != controlled_axis
        }
        if not isinstance(ground_speed, int | float) or float(ground_speed) > 0.05:
            reasons.append("aircraft is not verified stationary")
        if not isinstance(parking_brake, int | float) or float(parking_brake) < 0.95:
            reasons.append("parking brake is not verified set")
        if autopilot is not False:
            reasons.append("autopilot is not verified disengaged")
        if any(
            not isinstance(value, int | float) or abs(float(value)) > 0.05
            for value in physical_inputs.values()
        ):
            reasons.append("physical controls are not verified neutral")
        expected_target = self.whitelist.get(intent.semantic_action)
        if expected_target != intent.target:
            reasons.append("semantic action or target is not whitelisted")
        limits = self.value_limits.get(intent.semantic_action)
        if limits is None or any(
            not limits[0] <= item <= limits[1] for item in intent.requested_values
        ):
            reasons.append("requested value is outside the approved envelope")
        if any(not math.isfinite(item) for item in intent.requested_values):
            reasons.append("requested value is not finite")
        return WriteDecision(
            allowed=not reasons,
            reasons=tuple(reasons),
            limited_values=intent.requested_values if not reasons else (),
        )


class ControlledWriteGateway(Protocol):
    manager_id: str

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]: ...

    async def write_dref(
        self, permit: WritePermit, dataref: str, values: tuple[float, ...]
    ) -> None: ...

    async def write_controls(
        self, permit: WritePermit, values: tuple[float, ...], aircraft: int = 0
    ) -> None: ...


class ControlledXpcGateway:
    """Capability-gated XPC writer for an explicitly authorized ground-test composition root."""

    def __init__(
        self,
        manager_id: str,
        host: str | None = None,
        port: int | None = None,
        timeout_s: float = 0.25,
    ) -> None:
        self.manager_id = manager_id
        settings = get_settings()
        self.host = host or settings.xpc_host
        self.port = settings.xpc_port if port is None else port
        self.timeout_s = timeout_s
        self._reader = ReadOnlyXpcGateway(self.host, self.port, timeout_s)

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        return await self._reader.read_datarefs(datarefs)

    @staticmethod
    def build_dref_packet(dataref: str, values: tuple[float, ...]) -> bytes:
        encoded = dataref.encode("utf-8")
        if not encoded or len(encoded) > 255:
            raise ValueError("DREF name must contain 1..255 encoded bytes")
        if not values or len(values) > 255 or any(not math.isfinite(item) for item in values):
            raise ValueError("DREF requires 1..255 finite values")
        return (
            struct.pack("<4sx", b"DREF")
            + struct.pack(f"<B{len(encoded)}sB", len(encoded), encoded, len(values))
            + struct.pack(f"<{len(values)}f", *values)
        )

    @staticmethod
    def build_command_packet(
        command: str, operation: Literal["once", "begin", "end"] = "once"
    ) -> bytes:
        encoded = command.encode("utf-8")
        if not encoded or len(encoded) > 255:
            raise ValueError("Command must contain 1..255 encoded bytes")
        header = {"once": b"COMM", "begin": b"BCOM", "end": b"ECOM"}[operation]
        return struct.pack("<4sx", header) + struct.pack(
            f"<B{len(encoded)}s", len(encoded), encoded
        )

    @staticmethod
    def build_ctrl_packet(values: tuple[float, ...], aircraft: int = 0) -> bytes:
        if not 1 <= len(values) <= 7 or not 0 <= aircraft <= 20:
            raise ValueError("CTRL requires 1..7 values and aircraft 0..20")
        if any(not math.isfinite(item) for item in values):
            raise ValueError("CTRL values must be finite")
        padded = list(values[:6]) + [-998.0] * (6 - min(len(values), 6))
        packet = struct.pack("<4sx", b"CTRL")
        for index, value in enumerate(padded):
            if index == 4:
                gear = -1 if math.isclose(value, -998.0, abs_tol=1e-4) else int(value)
                if gear not in {-1, 0, 1}:
                    raise ValueError("CTRL gear must be -1, 0, or 1")
                packet += struct.pack("b", gear)
            else:
                packet += struct.pack("<f", value)
        packet += struct.pack("B", aircraft)
        if len(values) == 7:
            packet += struct.pack("<f", values[6])
        return packet

    async def write_dref(
        self, permit: WritePermit, dataref: str, values: tuple[float, ...]
    ) -> None:
        permit.consume(dataref, values, self.manager_id)
        packet = self.build_dref_packet(dataref, values)
        with behavior.transmission("discrete", dataref, values, origin="ground_test"):
            await asyncio.to_thread(self._write_packet_sync, packet)

    async def write_controls(
        self, permit: WritePermit, values: tuple[float, ...], aircraft: int = 0
    ) -> None:
        target = f"CTRL:{aircraft}"
        permit.consume(target, values, self.manager_id)
        packet = self.build_ctrl_packet(values, aircraft)
        with behavior.transmission("continuous", target, values, origin="ground_test"):
            await asyncio.to_thread(self._write_packet_sync, packet)

    def _write_packet_sync(self, packet: bytes) -> None:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
                sock.settimeout(self.timeout_s)
                sock.sendto(packet, (self.host, self.port))
                behavior.packet_sent()
        except (TimeoutError, OSError) as exc:
            raise XpcConnectionError(
                f"Controlled XPC write failed for {self.host}:{self.port}: {exc}"
            ) from exc
