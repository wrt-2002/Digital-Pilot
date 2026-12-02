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
from digital_pilot.ground_control import ControlledXpcGateway
from digital_pilot.provenance import FlightSceneBaseline, FlightWriteAuthorization
from digital_pilot.safety import AircraftStateContinuityMonitor
from digital_pilot.settings import get_settings
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway, XpcConnectionError
from digital_pilot.types import AircraftStateSnapshot, ControlOutput, FrozenModel

FlightStage = Literal["G12", "G13", "G14"]
UNREVIEWED_MARKERS = ("pending", "placeholder", "unreviewed", "todo", "tbd")
PLANEPATH_OVERRIDE_DATAREF = "sim/operation/override/override_planepath"
PLANEPATH_OVERRIDE_LENGTH = 20


def planepath_override_values(enabled: bool) -> tuple[float, ...]:
    """Return the complete X-Plane override array expected by XPC 1.2.1."""
    value = 1.0 if enabled else 0.0
    return (value,) * PLANEPATH_OVERRIDE_LENGTH


def is_reviewed_source(value: str) -> bool:
    normalized = value.strip().lower()
    return bool(normalized) and not any(marker in normalized for marker in UNREVIEWED_MARKERS)


class FlightAuthorityState(StrEnum):
    OBSERVE_ONLY = "OBSERVE_ONLY"
    REQUESTED = "REQUESTED"
    ACTIVE = "ACTIVE"
    ABORTING = "ABORTING"
    RELEASING = "RELEASING"
    RELEASED = "RELEASED"
    REVOKED = "REVOKED"
    FAULTED = "FAULTED"
    EMERGENCY_STOPPED = "EMERGENCY_STOPPED"


class SignalBand(FrozenModel):
    minimum: float
    maximum: float
    unit: str
    source_key: str
    max_rate_per_s: float | None = None

    @property
    def valid(self) -> bool:
        return (
            math.isfinite(self.minimum)
            and math.isfinite(self.maximum)
            and self.minimum < self.maximum
            and bool(self.unit)
            and bool(self.source_key)
            and (self.max_rate_per_s is None or self.max_rate_per_s > 0.0)
        )


class FlightControlIntent(FrozenModel):
    run_id: str
    stage: FlightStage
    phase_id: str
    requested_output: ControlOutput
    upstream_intent_id: str
    telemetry_id: str
    simulator_time_s: float


class FlightWriteDecision(FrozenModel):
    allowed: bool
    abort_required: bool = False
    reasons: tuple[str, ...] = ()
    output: ControlOutput | None = None


class FlightWriteAuditRecord(FrozenModel):
    monotonic_s: float
    wall_time: datetime = Field(default_factory=lambda: datetime.now(UTC))
    run_id: str
    stage: FlightStage
    phase_id: str
    config_id: str
    config_version: str
    scene_digest: str
    snapshot_sequence: int
    simulator_time_s: float | None
    authority_state: FlightAuthorityState
    requested_output: ControlOutput
    actual_readback: tuple[float, ...] | None = None
    safety_allowed: bool
    safety_reasons: tuple[str, ...] = ()
    sent: bool = False
    aborting: bool = False
    released: bool = False
    upstream_intent_id: str
    telemetry_id: str


class JsonlFlightAudit:
    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, record: FlightWriteAuditRecord) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(record.model_dump_json() + "\n")
            stream.flush()


@dataclass(frozen=True)
class FlightLease:
    lease_id: str
    manager_id: str
    run_id: str
    stage: FlightStage
    scene_digest: str
    expires_monotonic_s: float
    max_writes: int


@dataclass
class FlightWritePermit:
    permit_id: str
    lease_id: str
    manager_id: str
    run_id: str
    stage: FlightStage
    scene_digest: str
    values: tuple[float, ...]
    expires_monotonic_s: float
    _used: bool = field(default=False, init=False, repr=False)

    def consume(self, values: tuple[float, ...], manager_id: str) -> None:
        if self._used:
            raise PermissionError("Flight write permit has already been consumed")
        if time.monotonic() > self.expires_monotonic_s:
            raise PermissionError("Flight write permit expired")
        if manager_id != self.manager_id or values != self.values:
            raise PermissionError("Flight write permit does not match the requested operation")
        self._used = True


@dataclass
class FlightDatarefPermit:
    permit_id: str
    lease_id: str
    manager_id: str
    run_id: str
    stage: FlightStage
    scene_digest: str
    dataref: str
    values: tuple[float, ...]
    expires_monotonic_s: float
    _used: bool = field(default=False, init=False, repr=False)

    def consume(self, dataref: str, values: tuple[float, ...], manager_id: str) -> None:
        if self._used:
            raise PermissionError("Flight DataRef permit has already been consumed")
        if time.monotonic() > self.expires_monotonic_s:
            raise PermissionError("Flight DataRef permit expired")
        if manager_id != self.manager_id or dataref != self.dataref or values != self.values:
            raise PermissionError("Flight DataRef permit does not match the requested operation")
        self._used = True


@dataclass
class FlightCommandPermit:
    permit_id: str
    lease_id: str
    manager_id: str
    run_id: str
    stage: FlightStage
    scene_digest: str
    command: str
    operation: Literal["once", "begin", "end"]
    expires_monotonic_s: float
    _used: bool = field(default=False, init=False, repr=False)

    def consume(
        self,
        command: str,
        operation: Literal["once", "begin", "end"],
        manager_id: str,
    ) -> None:
        if self._used:
            raise PermissionError("Flight command permit has already been consumed")
        if time.monotonic() > self.expires_monotonic_s:
            raise PermissionError("Flight command permit expired")
        if manager_id != self.manager_id or command != self.command or operation != self.operation:
            raise PermissionError("Flight command permit does not match the requested operation")
        self._used = True


@dataclass
class FlightPositionPermit:
    permit_id: str
    lease_id: str
    manager_id: str
    run_id: str
    stage: FlightStage
    scene_digest: str
    aircraft_index: int
    values: tuple[float, float, float, float, float, float, float]
    expires_monotonic_s: float
    _used: bool = field(default=False, init=False, repr=False)

    def consume(
        self,
        aircraft_index: int,
        values: tuple[float, float, float, float, float, float, float],
        manager_id: str,
    ) -> None:
        if self._used:
            raise PermissionError("Flight position permit has already been consumed")
        if time.monotonic() > self.expires_monotonic_s:
            raise PermissionError("Flight position permit expired")
        if (
            manager_id != self.manager_id
            or aircraft_index != self.aircraft_index
            or values != self.values
        ):
            raise PermissionError("Flight position permit does not match the requested operation")
        self._used = True


class FlightControlAuthorityManager:
    def __init__(self) -> None:
        self.manager_id = str(uuid4())
        self.state = FlightAuthorityState.OBSERVE_ONLY
        self.reason: str | None = None
        self._lease: FlightLease | None = None
        self._issued_writes = 0

    @property
    def active_run_id(self) -> str:
        if self._lease is None:
            raise PermissionError("No flight-control lease is present")
        return self._lease.run_id

    @property
    def active_scene_digest(self) -> str:
        if self._lease is None:
            raise PermissionError("No flight-control lease is present")
        return self._lease.scene_digest

    @property
    def lease_remaining_s(self) -> float:
        lease = self._require_writable_lease()
        return max(0.0, lease.expires_monotonic_s - time.monotonic())

    def request_lease(
        self,
        authorization: FlightWriteAuthorization,
        stage: FlightStage,
        *,
        ttl_s: float,
        max_writes: int,
    ) -> FlightLease:
        if self.state is not FlightAuthorityState.OBSERVE_ONLY:
            raise PermissionError(f"Flight authority unavailable from {self.state}")
        self.state = FlightAuthorityState.REQUESTED
        if not authorization.valid or stage not in authorization.allowed_stages:
            self.revoke("flight authorization is invalid or does not cover the stage")
            raise PermissionError(self.reason)
        if not 0.0 < ttl_s <= 600.0 or not 1 <= max_writes <= 100_000:
            self.revoke("flight lease limits are invalid")
            raise ValueError(self.reason)
        lease = FlightLease(
            lease_id=str(uuid4()),
            manager_id=self.manager_id,
            run_id=authorization.run_id,
            stage=stage,
            scene_digest=authorization.scene.immutable_digest,
            expires_monotonic_s=time.monotonic() + ttl_s,
            max_writes=max_writes,
        )
        self._lease = lease
        self._issued_writes = 0
        self.state = FlightAuthorityState.ACTIVE
        return lease

    def renew_lease(
        self,
        authorization: FlightWriteAuthorization,
        stage: FlightStage,
        *,
        ttl_s: float,
        max_writes: int,
    ) -> FlightLease:
        current = self._require_active_lease()
        if (
            not authorization.valid
            or authorization.run_id != current.run_id
            or authorization.scene.immutable_digest != current.scene_digest
            or stage != current.stage
        ):
            self.revoke("flight lease renewal does not match the active authorization")
            raise PermissionError(self.reason)
        if not 0.0 < ttl_s <= 600.0 or not 1 <= max_writes <= 100_000:
            self.revoke("flight lease renewal limits are invalid")
            raise ValueError(self.reason)
        lease = FlightLease(
            lease_id=str(uuid4()),
            manager_id=self.manager_id,
            run_id=current.run_id,
            stage=current.stage,
            scene_digest=current.scene_digest,
            expires_monotonic_s=time.monotonic() + ttl_s,
            max_writes=max_writes,
        )
        self._lease = lease
        self._issued_writes = 0
        return lease

    def issue_permit(self, output: ControlOutput) -> FlightWritePermit:
        lease = self._reserve_write()
        values = control_values(output)
        return FlightWritePermit(
            permit_id=str(uuid4()),
            lease_id=lease.lease_id,
            manager_id=self.manager_id,
            run_id=lease.run_id,
            stage=lease.stage,
            scene_digest=lease.scene_digest,
            values=values,
            expires_monotonic_s=lease.expires_monotonic_s,
        )

    def issue_dataref_permit(self, dataref: str, values: tuple[float, ...]) -> FlightDatarefPermit:
        if not dataref or not values or len(values) > 255:
            raise ValueError("Flight DataRef permit requires a target and 1..255 values")
        if any(not math.isfinite(value) for value in values):
            raise ValueError("Flight DataRef permit values must be finite")
        lease = self._reserve_write()
        return FlightDatarefPermit(
            permit_id=str(uuid4()),
            lease_id=lease.lease_id,
            manager_id=self.manager_id,
            run_id=lease.run_id,
            stage=lease.stage,
            scene_digest=lease.scene_digest,
            dataref=dataref,
            values=values,
            expires_monotonic_s=lease.expires_monotonic_s,
        )

    def issue_command_permit(
        self, command: str, operation: Literal["once", "begin", "end"]
    ) -> FlightCommandPermit:
        if not command or operation not in {"once", "begin", "end"}:
            raise ValueError("Flight command permit requires a command and operation")
        lease = self._reserve_write()
        return FlightCommandPermit(
            permit_id=str(uuid4()),
            lease_id=lease.lease_id,
            manager_id=self.manager_id,
            run_id=lease.run_id,
            stage=lease.stage,
            scene_digest=lease.scene_digest,
            command=command,
            operation=operation,
            expires_monotonic_s=lease.expires_monotonic_s,
        )

    def issue_position_permit(
        self,
        values: tuple[float, float, float, float, float, float, float],
        *,
        aircraft_index: int = 0,
    ) -> FlightPositionPermit:
        if not 0 <= aircraft_index <= 255:
            raise ValueError("Flight position aircraft index must be within 0..255")
        if any(not math.isfinite(value) for value in values):
            raise ValueError("Flight position permit values must be finite")
        latitude, longitude, altitude_m, roll, pitch, heading, gear = values
        if not -90.0 <= latitude <= 90.0 or not -180.0 <= longitude <= 180.0:
            raise ValueError("Flight position latitude/longitude are invalid")
        if not -1000.0 <= altitude_m <= 30_000.0:
            raise ValueError("Flight position altitude is invalid")
        if abs(roll) > 180.0 or abs(pitch) > 90.0 or not 0.0 <= heading < 360.0:
            raise ValueError("Flight position attitude is invalid")
        if gear not in {0.0, 1.0}:
            raise ValueError("Flight position gear must be 0 or 1")
        lease = self._reserve_write()
        return FlightPositionPermit(
            permit_id=str(uuid4()),
            lease_id=lease.lease_id,
            manager_id=self.manager_id,
            run_id=lease.run_id,
            stage=lease.stage,
            scene_digest=lease.scene_digest,
            aircraft_index=aircraft_index,
            values=values,
            expires_monotonic_s=lease.expires_monotonic_s,
        )

    def _reserve_write(self) -> FlightLease:
        lease = self._require_writable_lease()
        if self._issued_writes >= lease.max_writes:
            self.revoke("flight lease write count exhausted")
            raise PermissionError(self.reason)
        self._issued_writes += 1
        return lease

    def begin_abort(self, reason: str) -> None:
        self._require_active_lease()
        self.state = FlightAuthorityState.ABORTING
        self.reason = reason

    def release(self) -> None:
        if self.state not in {FlightAuthorityState.ACTIVE, FlightAuthorityState.ABORTING}:
            raise PermissionError("No releasable flight-control lease")
        self.state = FlightAuthorityState.RELEASING
        self._lease = None
        self.state = FlightAuthorityState.RELEASED

    def revoke(self, reason: str) -> None:
        self._lease = None
        self.state = FlightAuthorityState.REVOKED
        self.reason = reason

    def fault(self, reason: str) -> None:
        self._lease = None
        self.state = FlightAuthorityState.FAULTED
        self.reason = reason

    def emergency_stop(self, reason: str) -> None:
        self._lease = None
        self.state = FlightAuthorityState.EMERGENCY_STOPPED
        self.reason = reason

    def _require_active_lease(self) -> FlightLease:
        lease = self._lease
        if self.state is not FlightAuthorityState.ACTIVE or lease is None:
            raise PermissionError("No active flight-control lease")
        if time.monotonic() > lease.expires_monotonic_s:
            self.revoke("flight-control watchdog expired")
            raise PermissionError(self.reason)
        return lease

    def _require_writable_lease(self) -> FlightLease:
        if self.state is FlightAuthorityState.ACTIVE:
            return self._require_active_lease()
        lease = self._lease
        if self.state is not FlightAuthorityState.ABORTING or lease is None:
            raise PermissionError("No writable flight-control lease")
        if time.monotonic() > lease.expires_monotonic_s:
            self.revoke("flight-control watchdog expired during abort")
            raise PermissionError(self.reason)
        return lease


def control_values(output: ControlOutput) -> tuple[float, ...]:
    throttle = -998.0 if output.throttle is None else output.throttle
    return (output.pitch, output.roll, output.yaw, throttle)


class ControlledFlightGateway(Protocol):
    manager_id: str

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]: ...

    async def write_controls(self, permit: FlightWritePermit, output: ControlOutput) -> None: ...

    async def write_dataref(
        self, permit: FlightDatarefPermit, dataref: str, values: tuple[float, ...]
    ) -> None: ...

    async def write_command(
        self,
        permit: FlightCommandPermit,
        command: str,
        operation: Literal["once", "begin", "end"],
    ) -> None: ...

    async def write_position(
        self,
        permit: FlightPositionPermit,
        values: tuple[float, float, float, float, float, float, float],
        *,
        aircraft_index: int = 0,
    ) -> None: ...


class ControlledFlightXpcGateway:
    """Flight-only composition root; never constructed by offline or shadow runtimes."""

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

    async def write_controls(self, permit: FlightWritePermit, output: ControlOutput) -> None:
        values = control_values(output)
        permit.consume(values, self.manager_id)
        packet = ControlledXpcGateway.build_ctrl_packet(values)
        with behavior.transmission(
            "continuous", "CTRL:0", values, origin="simulator",
            pitch=output.pitch, roll=output.roll, yaw=output.yaw, throttle=output.throttle,
        ):
            await asyncio.to_thread(self._write_packet_sync, packet)

    async def write_dataref(
        self, permit: FlightDatarefPermit, dataref: str, values: tuple[float, ...]
    ) -> None:
        permit.consume(dataref, values, self.manager_id)
        packet = ControlledXpcGateway.build_dref_packet(dataref, values)
        with behavior.transmission("discrete", dataref, values, origin="simulator"):
            await asyncio.to_thread(self._write_packet_sync, packet)

    async def write_command(
        self,
        permit: FlightCommandPermit,
        command: str,
        operation: Literal["once", "begin", "end"],
    ) -> None:
        permit.consume(command, operation, self.manager_id)
        packet = ControlledXpcGateway.build_command_packet(command, operation)
        with behavior.transmission("discrete", command, None, operation, origin="simulator"):
            await asyncio.to_thread(self._write_packet_sync, packet)

    @staticmethod
    def build_position_packet(
        values: tuple[float, float, float, float, float, float, float],
        *,
        aircraft_index: int = 0,
    ) -> bytes:
        if not 0 <= aircraft_index <= 255:
            raise ValueError("POSI aircraft index must be within 0..255")
        if len(values) != 7 or any(not math.isfinite(value) for value in values):
            raise ValueError("POSI requires seven finite values")
        # The deployed XPlaneConnect 1.2.1 plugin uses the legacy 34-byte POSI
        # payload used by NASA's Python client (seven float32 values).  Newer
        # Java/protocol documentation describes a mixed double/float payload;
        # sending that to 1.2.1 corrupts the decoded position.
        return struct.pack(
            "<4sxB7f",
            b"POSI",
            aircraft_index,
            *values,
        )

    async def write_position(
        self,
        permit: FlightPositionPermit,
        values: tuple[float, float, float, float, float, float, float],
        *,
        aircraft_index: int = 0,
    ) -> None:
        permit.consume(aircraft_index, values, self.manager_id)
        packet = self.build_position_packet(values, aircraft_index=aircraft_index)
        with behavior.transmission(
            "discrete", f"POSI:{aircraft_index}", values, origin="test_setup"
        ):
            await asyncio.to_thread(self._write_packet_sync, packet)

    def _write_packet_sync(self, packet: bytes) -> None:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
                sock.settimeout(self.timeout_s)
                sock.sendto(packet, (self.host, self.port))
                behavior.packet_sent()
        except (TimeoutError, OSError) as exc:
            raise XpcConnectionError(
                f"Controlled flight XPC write failed for {self.host}:{self.port}: {exc}"
            ) from exc


class FlightEnvelopeSupervisor:
    def __init__(
        self,
        signal_bands: dict[str, SignalBand],
        output_bands: dict[str, SignalBand],
        *,
        max_snapshot_age_s: float,
        max_sim_time_step_s: float,
    ) -> None:
        if not signal_bands or not output_bands:
            raise ValueError("Flight envelope requires state and output bands")
        if any(not band.valid for band in (*signal_bands.values(), *output_bands.values())):
            raise ValueError("Flight envelope contains invalid or unsourced bands")
        if any(
            not is_reviewed_source(band.source_key)
            for band in (*signal_bands.values(), *output_bands.values())
        ):
            raise ValueError("Flight envelope contains pending or placeholder sources")
        if any(band.max_rate_per_s is None for band in output_bands.values()):
            raise ValueError("Every flight output band requires an approved rate limit")
        self.signal_bands = dict(signal_bands)
        self.output_bands = dict(output_bands)
        self.continuity = AircraftStateContinuityMonitor(
            max_wall_age_s=max_snapshot_age_s,
            max_sim_time_step_s=max_sim_time_step_s,
        )
        self._last_output: dict[str, float] | None = None
        self._last_simulator_time_s: float | None = None

    def review(
        self,
        intent: FlightControlIntent,
        snapshot: AircraftStateSnapshot,
        authorization: FlightWriteAuthorization,
        scene: FlightSceneBaseline,
        *,
        fingerprint_matches: bool,
        telemetry_healthy: bool,
        conflict_detected: bool,
    ) -> FlightWriteDecision:
        reasons: list[str] = []
        if not authorization.valid or authorization.run_id != intent.run_id:
            reasons.append("invalid RUN_ID-bound flight authorization")
        if intent.stage not in authorization.allowed_stages:
            reasons.append("flight stage is not authorized")
        if (
            not scene.all_confirmed
            or scene.immutable_digest != authorization.scene.immutable_digest
        ):
            reasons.append("reviewed flight scene changed or is incomplete")
        if not fingerprint_matches:
            reasons.append("session fingerprint changed")
        if not telemetry_healthy:
            reasons.append("flight evidence telemetry is unavailable")
        if conflict_detected:
            reasons.append("mutual-control conflict detected")
        if snapshot.aircraft_id != authorization.aircraft_id:
            reasons.append("aircraft identity changed")
        try:
            self.continuity.observe(snapshot)
        except ValueError as exc:
            reasons.append(str(exc))
        if snapshot.signals.get("automation.autopilot_engaged") is not False:
            reasons.append("autopilot is not verified disengaged")
        for signal, band in self.signal_bands.items():
            value = snapshot.signals.get(signal)
            if not isinstance(value, int | float) or isinstance(value, bool):
                reasons.append(f"required numeric signal unavailable: {signal}")
            elif not band.minimum <= float(value) <= band.maximum:
                reasons.append(f"state outside approved envelope: {signal}")
        output_values = {
            "pitch": intent.requested_output.pitch,
            "roll": intent.requested_output.roll,
            "yaw": intent.requested_output.yaw,
            "throttle": intent.requested_output.throttle,
        }
        for name, band in self.output_bands.items():
            value = output_values.get(name)
            if value is None or not band.minimum <= value <= band.maximum:
                reasons.append(f"control outside approved envelope: {name}")
        current_numeric = {
            name: float(value) for name, value in output_values.items() if value is not None
        }
        if self._last_output is not None and self._last_simulator_time_s is not None:
            delta_s = intent.simulator_time_s - self._last_simulator_time_s
            if delta_s <= 0.0:
                reasons.append("control rate cannot be verified without advancing simulator time")
            else:
                for name, value in current_numeric.items():
                    band = self.output_bands[name]
                    assert band.max_rate_per_s is not None
                    rate = abs(value - self._last_output[name]) / delta_s
                    if rate > band.max_rate_per_s:
                        reasons.append(f"control rate outside approved envelope: {name}")
        if not reasons:
            self._last_output = current_numeric
            self._last_simulator_time_s = intent.simulator_time_s
        return FlightWriteDecision(
            allowed=not reasons,
            abort_required=bool(reasons),
            reasons=tuple(reasons),
            output=intent.requested_output if not reasons else None,
        )
