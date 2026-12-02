from __future__ import annotations

import csv
import struct
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from digital_pilot import behavior
from digital_pilot.ground_control import (
    ControlledXpcGateway,
    GroundAuthorityState,
    GroundControlAuthorityManager,
    GroundWriteSafetySupervisor,
    JsonlWriteAudit,
    WriteIntent,
    WritePermit,
)
from digital_pilot.ground_tests import (
    AxisEnvelope,
    ContinuousAxisSequencer,
    G9DiscreteExecutor,
    G10ContinuousExecutor,
    G11TaxiExecutor,
    GroundTestConfig,
    TaxiEnvelope,
    TaxiState,
    TaxiStateMachine,
)
from digital_pilot.provenance import GroundWriteAuthorization, SceneBaseline
from digital_pilot.types import AircraftStateSnapshot

CONFIG = Path("configs/ground_tests/c172sp_steam_controlled_ground.yaml")


def _behavior_rows(capture: behavior.BehaviorRecorder, name: str) -> list[dict[str, str]]:
    with (capture.directory / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _scene(**updates: bool) -> SceneBaseline:
    values: dict[str, object] = {
        "simulator_desktop_only": True,
        "aircraft_id": "xplane11.laminar.c172sp.steam",
        "aircraft_cold_or_checkpoint_static": True,
        "safe_parking_location": True,
        "parking_brake_set": True,
        "no_surrounding_traffic": True,
        "no_control_conflict": True,
        "emergency_stop_ready": True,
        "multiplayer_disabled": True,
        "weather": "recorded",
        "payload": "recorded",
    }
    values.update(updates)
    return SceneBaseline.model_validate(values)


def _authorization(
    scene: SceneBaseline | None = None, text: str | None = None
) -> GroundWriteAuthorization:
    run_id = "20260825-180000"
    actual_scene = scene or _scene()
    return GroundWriteAuthorization(
        run_id=run_id,
        exact_text=text or f"我授权 RUN_ID={run_id} 在 X-Plane 11 隔离场景执行 G9-G11 写入测试",
        received_at=datetime.now(UTC),
        allowed_stages=("G9", "G10", "G11"),
        aircraft_id=actual_scene.aircraft_id,
        scene=actual_scene,
    )


def _snapshot(**updates: object) -> AircraftStateSnapshot:
    values: dict[str, object] = {
        "timestamp": datetime.now(UTC),
        "sequence": 1,
        "request_sequence": 1,
        "simulator_time_s": 10.0,
        "aircraft_id": "xplane11.laminar.c172sp.steam",
        "aircraft_identity_token": "c172",
        "signals": {
            "lighting.beacon": False,
            "ground.speed_mps": 0.0,
            "controls.parking_brake_ratio": 1.0,
            "automation.autopilot_engaged": False,
            "pilot_input.pitch": 0.0,
            "pilot_input.roll": 0.0,
            "pilot_input.yaw": 0.0,
        },
        "source": "fixture",
    }
    values.update(updates)
    return AircraftStateSnapshot.model_validate(values)


def test_official_dref_command_and_ctrl_packet_vectors() -> None:
    dref = ControlledXpcGateway.build_dref_packet("sim/test/value", (0.25,))
    name = b"sim/test/value"
    assert dref == b"DREF\x00" + bytes([len(name)]) + name + b"\x01" + struct.pack("<f", 0.25)
    assert ControlledXpcGateway.build_command_packet("sim/test/do") == (b"COMM\x00\x0bsim/test/do")
    assert ControlledXpcGateway.build_command_packet("sim/test/do", "begin").startswith(b"BCOM\x00")
    assert ControlledXpcGateway.build_command_packet("sim/test/do", "end").startswith(b"ECOM\x00")
    ctrl = ControlledXpcGateway.build_ctrl_packet((0.1, -0.2, 0.3, 0.4))
    assert ctrl.startswith(b"CTRL\x00") and len(ctrl) == 27


@pytest.mark.parametrize(
    "builder,args",
    [
        (ControlledXpcGateway.build_dref_packet, ("", (1.0,))),
        (ControlledXpcGateway.build_dref_packet, ("sim/test", (float("nan"),))),
        (ControlledXpcGateway.build_dref_packet, ("sim/test", tuple(float(i) for i in range(256)))),
        (ControlledXpcGateway.build_command_packet, ("",)),
        (ControlledXpcGateway.build_ctrl_packet, ((),)),
        (ControlledXpcGateway.build_ctrl_packet, ((0.0, 0.0, 0.0, 0.0, 2.0),)),
    ],
)
def test_packet_builders_reject_invalid_input(builder: object, args: tuple[object, ...]) -> None:
    with pytest.raises(ValueError):
        builder(*args)  # type: ignore[operator]


def test_authority_permits_are_bound_single_use_and_watchdog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [100.0]
    monkeypatch.setattr("digital_pilot.ground_control.time.monotonic", lambda: clock[0])
    manager = GroundControlAuthorityManager()
    manager.request_lease(_authorization(), "G9", ttl_s=1.0, max_writes=2)
    permit = manager.issue_permit("sim/test", (1.0,))
    permit.consume("sim/test", (1.0,), manager.manager_id)
    with pytest.raises(PermissionError, match="already"):
        permit.consume("sim/test", (1.0,), manager.manager_id)
    other = manager.issue_permit("sim/test", (0.0,))
    with pytest.raises(PermissionError, match="match"):
        other.consume("sim/other", (0.0,), manager.manager_id)
    clock[0] = 102.0
    with pytest.raises(PermissionError, match="watchdog"):
        manager.assert_watchdog()
    assert manager.state is GroundAuthorityState.REVOKED


def test_authority_rejects_bad_authorization_and_supports_emergency_stop() -> None:
    manager = GroundControlAuthorityManager()
    bad = _authorization(text="not authorized")
    with pytest.raises(PermissionError, match="authorization"):
        manager.request_lease(bad, "G9", ttl_s=1.0, max_writes=1)
    assert manager.state is GroundAuthorityState.REVOKED
    manager = GroundControlAuthorityManager()
    manager.emergency_stop("operator")
    with pytest.raises(PermissionError):
        manager.request_lease(_authorization(), "G9", ttl_s=1.0, max_writes=1)


def test_authority_rejects_bad_lease_limits_exhaustion_and_inactive_release() -> None:
    manager = GroundControlAuthorityManager()
    with pytest.raises(ValueError, match="lease limits"):
        manager.request_lease(_authorization(), "G9", ttl_s=31.0, max_writes=1)
    manager = GroundControlAuthorityManager()
    manager.request_lease(_authorization(), "G9", ttl_s=1.0, max_writes=1)
    manager.issue_permit("sim/test", (1.0,))
    with pytest.raises(PermissionError, match="exhausted"):
        manager.issue_permit("sim/test", (0.0,))
    manager = GroundControlAuthorityManager()
    with pytest.raises(PermissionError, match="No active"):
        manager.release()
    manager.fault("fault")
    assert manager.state is GroundAuthorityState.FAULTED


def test_permit_expiration_and_nonfinite_issue(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [10.0]
    monkeypatch.setattr("digital_pilot.ground_control.time.monotonic", lambda: clock[0])
    permit = WritePermit(
        permit_id="permit",
        lease_id="lease",
        manager_id="manager",
        run_id="run",
        stage="G9",
        target="sim/test",
        values=(1.0,),
        expires_monotonic_s=11.0,
    )
    clock[0] = 12.0
    with pytest.raises(PermissionError, match="expired"):
        permit.consume("sim/test", (1.0,), "manager")
    manager = GroundControlAuthorityManager()
    manager.request_lease(_authorization(), "G9", ttl_s=1.0, max_writes=1)
    with pytest.raises(ValueError, match="finite"):
        manager.issue_permit("sim/test", (float("inf"),))


def test_ground_safety_is_fail_closed_for_each_gate() -> None:
    config = GroundTestConfig.load(CONFIG)
    safety = GroundWriteSafetySupervisor(
        {config.g9.semantic_action: config.g9.dataref},
        {config.g9.semantic_action: config.g9.allowed_values},
    )
    auth = _authorization()
    intent = WriteIntent(
        run_id=auth.run_id,
        stage="G9",
        semantic_action=config.g9.semantic_action,
        target=config.g9.dataref,
        requested_values=(1.0,),
        original_values=(0.0,),
        upstream_intent_id="intent",
        telemetry_id="telemetry",
    )
    assert safety.review(
        intent,
        _snapshot(),
        auth,
        auth.scene,
        fingerprint_matches=True,
        telemetry_healthy=True,
        conflict_detected=False,
    ).allowed
    stale = _snapshot(timestamp=datetime.now(UTC) - timedelta(seconds=2))
    decision = safety.review(
        intent.model_copy(update={"target": "sim/forbidden", "requested_values": (2.0,)}),
        stale,
        auth,
        _scene(parking_brake_set=False),
        fingerprint_matches=False,
        telemetry_healthy=False,
        conflict_detected=True,
    )
    assert not decision.allowed
    assert len(decision.reasons) >= 7

    wrong_auth = _authorization(text="bad")
    wrong_snapshot = _snapshot(
        aircraft_id="other",
        signals={
            "ground.speed_mps": 1.0,
            "controls.parking_brake_ratio": 0.0,
            "automation.autopilot_engaged": True,
            "pilot_input.pitch": 0.1,
        },
    )
    decision = safety.review(
        intent.model_copy(update={"stage": "G10", "requested_values": (float("nan"),)}),
        wrong_snapshot,
        wrong_auth,
        wrong_auth.scene,
        fingerprint_matches=True,
        telemetry_healthy=True,
        conflict_detected=False,
    )
    assert not decision.allowed
    assert any("identity" in reason for reason in decision.reasons)


class _Socket:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.packet: bytes | None = None

    def __enter__(self) -> _Socket:
        return self

    def __exit__(self, *args: object) -> None:
        del args

    def settimeout(self, timeout: float) -> None:
        assert timeout > 0

    def sendto(self, packet: bytes, address: tuple[str, int]) -> None:
        if self.fail:
            raise TimeoutError("fail")
        assert address == ("127.0.0.1", 49009)
        self.packet = packet


def test_controlled_gateway_socket_path_wraps_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = ControlledXpcGateway("manager")
    fake = _Socket()
    monkeypatch.setattr("digital_pilot.ground_control.socket.socket", lambda *_: fake)
    gateway._write_packet_sync(b"DREF\x00packet")
    assert fake.packet == b"DREF\x00packet"
    monkeypatch.setattr("digital_pilot.ground_control.socket.socket", lambda *_: _Socket(fail=True))
    with pytest.raises(RuntimeError, match="Controlled XPC"):
        gateway._write_packet_sync(b"DREF\x00packet")


@pytest.mark.asyncio
async def test_controlled_gateway_consumes_permit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    authority = GroundControlAuthorityManager()
    authority.request_lease(_authorization(), "G9", ttl_s=1.0, max_writes=1)
    gateway = ControlledXpcGateway(authority.manager_id)
    sent: list[bytes] = []
    monkeypatch.setattr(gateway, "_write_packet_sync", sent.append)
    permit = authority.issue_permit("sim/test", (1.0,))
    await gateway.write_dref(permit, "sim/test", (1.0,))
    assert sent[0].startswith(b"DREF\x00")

    authority = GroundControlAuthorityManager()
    authority.request_lease(_authorization(), "G10", ttl_s=1.0, max_writes=1)
    gateway = ControlledXpcGateway(authority.manager_id)
    monkeypatch.setattr(gateway, "_write_packet_sync", sent.append)
    controls = (0.05,)
    permit = authority.issue_permit("CTRL:0", controls)
    await gateway.write_controls(permit, controls)
    assert sent[-1].startswith(b"CTRL\x00")


class _MemoryGateway:
    def __init__(self, manager_id: str, initial: float = 0.0, mismatch: bool = False) -> None:
        self.manager_id = manager_id
        self.value = initial
        self.mismatch = mismatch
        self.writes: list[float] = []

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        assert datarefs == ("sim/cockpit2/switches/beacon_on",)
        if self.mismatch and self.writes:
            return ((0.5,),)
        return ((self.value,),)

    async def write_dref(self, permit: object, dataref: str, values: tuple[float, ...]) -> None:
        permit.consume(dataref, values, self.manager_id)  # type: ignore[attr-defined]
        self.value = values[0]
        self.writes.append(values[0])

    async def write_controls(
        self, permit: object, values: tuple[float, ...], aircraft: int = 0
    ) -> None:
        raise AssertionError(f"unexpected CTRL write: {permit}, {values}, {aircraft}")


class _ControlGateway:
    def __init__(self, manager_id: str, *, mismatch: bool = False) -> None:
        self.manager_id = manager_id
        self.mismatch = mismatch
        self.values = {
            "sim/joystick/yoke_pitch_ratio": 0.0,
            "sim/joystick/yoke_roll_ratio": 0.0,
            "sim/joystick/yoke_heading_ratio": 0.0,
        }
        self.writes: list[tuple[float, ...]] = []

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        offset = 0.5 if self.mismatch and self.writes else 0.0
        return tuple((self.values[dataref] + offset,) for dataref in datarefs)

    async def write_dref(self, permit: object, dataref: str, values: tuple[float, ...]) -> None:
        raise AssertionError(f"unexpected DREF write: {permit}, {dataref}, {values}")

    async def write_controls(
        self, permit: object, values: tuple[float, ...], aircraft: int = 0
    ) -> None:
        permit.consume(f"CTRL:{aircraft}", values, self.manager_id)  # type: ignore[attr-defined]
        refs = tuple(self.values)
        for index, value in enumerate(values[:3]):
            if value != -998.0:
                self.values[refs[index]] = value
        self.writes.append(values)


class _TaxiGateway:
    def __init__(self, manager_id: str, *, overspeed: bool = False) -> None:
        self.manager_id = manager_id
        self.overspeed = overspeed
        self.throttle = 0.0
        self.brake = 1.0
        self.yaw = 0.0
        self.latitude = 30.0
        self.longitude = 120.0
        self.heading = 0.0
        self.sim_time = 1.0
        self.forced_groundspeed: float | None = None
        self.writes: list[tuple[str, float]] = []

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        rows = {
            "sim/cockpit2/engine/actuators/throttle_ratio": (self.throttle,) + (0.0,) * 7,
            "sim/cockpit2/controls/parking_brake_ratio": (self.brake,),
            "sim/joystick/yoke_heading_ratio": (self.yaw,),
            "sim/flightmodel/position/groundspeed": (
                self.forced_groundspeed
                if self.forced_groundspeed is not None
                else (0.5 if self.throttle > 0.0 and self.brake < 0.5 else 0.0),
            ),
        }
        return tuple(rows[dataref] for dataref in datarefs)

    async def write_dref(self, permit: object, dataref: str, values: tuple[float, ...]) -> None:
        permit.consume(dataref, values, self.manager_id)  # type: ignore[attr-defined]
        if "throttle" in dataref:
            self.throttle = values[0]
        else:
            self.brake = values[0]
        self.writes.append((dataref, values[0]))

    async def write_controls(
        self, permit: object, values: tuple[float, ...], aircraft: int = 0
    ) -> None:
        permit.consume(f"CTRL:{aircraft}", values, self.manager_id)  # type: ignore[attr-defined]
        self.yaw = values[2]
        self.writes.append(("CTRL:0", self.yaw))

    async def snapshot(self) -> AircraftStateSnapshot:
        moving = self.throttle > 0.0 and self.brake < 0.5
        speed = 2.1 if self.overspeed and moving else (0.5 if moving else 0.0)
        if moving:
            self.latitude += 1.0 / 111_111.0
            self.heading += self.yaw * 5.0
        self.sim_time += 0.1
        signals = dict(_snapshot().signals)
        signals.update(
            {
                "simulator.time_s": self.sim_time,
                "engine.running": True,
                "engine.throttle_ratio": self.throttle,
                "controls.parking_brake_ratio": self.brake,
                "ground.speed_mps": speed,
                "pilot_input.yaw": self.yaw,
                "position.latitude_deg": self.latitude,
                "position.longitude_deg": self.longitude,
                "navigation.heading_deg": self.heading,
            }
        )
        return _snapshot(simulator_time_s=self.sim_time, signals=signals)


@pytest.mark.asyncio
async def test_g9_transaction_changes_verifies_restores_and_releases(tmp_path: Path) -> None:
    config = GroundTestConfig.load(CONFIG)
    authority = GroundControlAuthorityManager()
    gateway = _MemoryGateway(authority.manager_id)
    safety = GroundWriteSafetySupervisor(
        {config.g9.semantic_action: config.g9.dataref},
        {config.g9.semantic_action: config.g9.allowed_values},
    )
    audit_path = tmp_path / "commands.jsonl"
    with behavior.capture(tmp_path, "test", "G9") as capture:
        assert capture is not None
        result = await G9DiscreteExecutor(
            config.g9, authority, safety, gateway, JsonlWriteAudit(audit_path)
        ).run(
            _snapshot(),
            _authorization(),
            _scene(),
            fingerprint_matches=True,
        )
        behavior.annotation(run_status="PASS")
    assert gateway.writes == [1.0, 1.0, 0.0]
    assert result.restored_readback == 0.0
    assert result.authority_released
    assert len(audit_path.read_text(encoding="utf-8").splitlines()) == 4
    attempts = _behavior_rows(capture, "discrete_actions.csv")
    assert [row["attempt"] for row in attempts] == ["1", "2", "3"]
    assert [float(row["actual"]) for row in attempts] == gateway.writes


@pytest.mark.asyncio
async def test_g9_rejects_before_send_when_scene_is_not_confirmed(tmp_path: Path) -> None:
    config = GroundTestConfig.load(CONFIG)
    authority = GroundControlAuthorityManager()
    gateway = _MemoryGateway(authority.manager_id)
    safety = GroundWriteSafetySupervisor(
        {config.g9.semantic_action: config.g9.dataref},
        {config.g9.semantic_action: config.g9.allowed_values},
    )
    scene = _scene(parking_brake_set=False)
    with pytest.raises(PermissionError):
        await G9DiscreteExecutor(
            config.g9, authority, safety, gateway, JsonlWriteAudit(tmp_path / "audit")
        ).run(_snapshot(), _authorization(scene), scene, fingerprint_matches=True)
    assert gateway.writes == []


@pytest.mark.asyncio
async def test_g9_readback_mismatch_attempts_restore_and_faults_if_unverifiable(
    tmp_path: Path,
) -> None:
    config = GroundTestConfig.load(CONFIG)
    authority = GroundControlAuthorityManager()
    gateway = _MemoryGateway(authority.manager_id, mismatch=True)
    safety = GroundWriteSafetySupervisor(
        {config.g9.semantic_action: config.g9.dataref},
        {config.g9.semantic_action: config.g9.allowed_values},
    )
    with pytest.raises(RuntimeError, match="readback"):
        await G9DiscreteExecutor(
            config.g9, authority, safety, gateway, JsonlWriteAudit(tmp_path / "audit")
        ).run(_snapshot(), _authorization(), _scene(), fingerprint_matches=True)
    assert gateway.writes == [1.0, 0.0]
    assert authority.state is GroundAuthorityState.FAULTED


@pytest.mark.asyncio
async def test_g10_executes_one_axis_at_a_time_and_returns_all_to_neutral(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("digital_pilot.ground_tests.asyncio.sleep", no_sleep)
    config = GroundTestConfig.load(CONFIG)
    authority = GroundControlAuthorityManager()
    gateway = _ControlGateway(authority.manager_id)
    whitelist = {f"control.{name}.set": "CTRL:0" for name in config.g10.axes}
    limits = {
        f"control.{name}.set": (axis.minimum, axis.maximum)
        for name, axis in config.g10.axes.items()
        if axis.minimum is not None and axis.maximum is not None
    }
    safety = GroundWriteSafetySupervisor(whitelist, limits)

    async def snapshot_reader() -> AircraftStateSnapshot:
        signals = dict(_snapshot().signals)
        signals.update(
            {
                "pilot_input.pitch": gateway.values["sim/joystick/yoke_pitch_ratio"],
                "pilot_input.roll": gateway.values["sim/joystick/yoke_roll_ratio"],
                "pilot_input.yaw": gateway.values["sim/joystick/yoke_heading_ratio"],
            }
        )
        return _snapshot(signals=signals)

    with behavior.capture(tmp_path, "test", "G10") as capture:
        assert capture is not None
        result = await G10ContinuousExecutor(
            config.g10,
            authority,
            safety,
            gateway,
            JsonlWriteAudit(tmp_path / "g10.jsonl"),
            snapshot_reader,
        ).run(_authorization(), _scene(), fingerprint_matches=True)
        behavior.annotation(run_status="PASS")
    assert result.writes == 12
    assert result.authority_released
    assert all(value == 0.0 for value in gateway.values.values())
    assert all(sum(value != -998.0 for value in controls) == 1 for controls in gateway.writes)
    samples = _behavior_rows(capture, "continuous_controls.csv")
    assert len(samples) == result.writes
    for row in samples:
        axis = row["name"].split(".")[1]
        assert float(row[axis]) == float(row[f"readback_{axis}"])


def test_g10_executor_rejects_disabled_config_and_wrong_capability(tmp_path: Path) -> None:
    config = GroundTestConfig.load(CONFIG)
    authority = GroundControlAuthorityManager()
    gateway = _ControlGateway(authority.manager_id)

    async def snapshot_reader() -> AircraftStateSnapshot:
        return _snapshot()

    with pytest.raises(ValueError, match="not enabled"):
        G10ContinuousExecutor(
            config.g10.model_copy(update={"enabled": False}),
            authority,
            GroundWriteSafetySupervisor({}, {}),
            gateway,
            JsonlWriteAudit(tmp_path / "audit"),
            snapshot_reader,
        )
    with pytest.raises(ValueError, match="capability roots"):
        G10ContinuousExecutor(
            config.g10,
            authority,
            GroundWriteSafetySupervisor({}, {}),
            _ControlGateway("other"),
            JsonlWriteAudit(tmp_path / "audit"),
            snapshot_reader,
        )


@pytest.mark.asyncio
async def test_g10_rejects_non_neutral_and_readback_mismatch_with_neutralization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("digital_pilot.ground_tests.asyncio.sleep", no_sleep)
    full = GroundTestConfig.load(CONFIG)
    pitch_only = full.g10.model_copy(update={"axes": {"pitch": full.g10.axes["pitch"]}})

    async def snapshot_reader() -> AircraftStateSnapshot:
        return _snapshot()

    authority = GroundControlAuthorityManager()
    non_neutral = _ControlGateway(authority.manager_id)
    non_neutral.values["sim/joystick/yoke_pitch_ratio"] = 0.02
    executor = G10ContinuousExecutor(
        pitch_only,
        authority,
        GroundWriteSafetySupervisor(
            {"control.pitch.set": "CTRL:0"}, {"control.pitch.set": (-0.05, 0.05)}
        ),
        non_neutral,
        JsonlWriteAudit(tmp_path / "non-neutral"),
        snapshot_reader,
    )
    with pytest.raises(PermissionError, match="not neutral"):
        await executor.run(_authorization(), _scene(), fingerprint_matches=True)
    assert authority.state is GroundAuthorityState.RELEASED

    authority = GroundControlAuthorityManager()
    mismatch = _ControlGateway(authority.manager_id, mismatch=True)
    executor = G10ContinuousExecutor(
        pitch_only,
        authority,
        GroundWriteSafetySupervisor(
            {"control.pitch.set": "CTRL:0"}, {"control.pitch.set": (-0.05, 0.05)}
        ),
        mismatch,
        JsonlWriteAudit(tmp_path / "mismatch"),
        snapshot_reader,
    )
    with pytest.raises(RuntimeError, match="readback mismatch"):
        await executor.run(_authorization(), _scene(), fingerprint_matches=True)
    assert authority.state is GroundAuthorityState.FAULTED


@pytest.mark.asyncio
async def test_g10_safety_denial_revokes_before_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("digital_pilot.ground_tests.asyncio.sleep", no_sleep)
    full = GroundTestConfig.load(CONFIG)
    pitch_only = full.g10.model_copy(update={"axes": {"pitch": full.g10.axes["pitch"]}})
    authority = GroundControlAuthorityManager()
    gateway = _ControlGateway(authority.manager_id)

    async def snapshot_reader() -> AircraftStateSnapshot:
        return _snapshot()

    executor = G10ContinuousExecutor(
        pitch_only,
        authority,
        GroundWriteSafetySupervisor(
            {"control.pitch.set": "CTRL:0"}, {"control.pitch.set": (-0.05, 0.05)}
        ),
        gateway,
        JsonlWriteAudit(tmp_path / "denied"),
        snapshot_reader,
    )
    with pytest.raises(PermissionError, match="fingerprint"):
        await executor.run(_authorization(), _scene(), fingerprint_matches=False)
    assert gateway.writes == []
    assert authority.state is GroundAuthorityState.REVOKED


@pytest.mark.asyncio
async def test_g11_taxi_moves_turns_stops_and_releases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("digital_pilot.ground_tests.asyncio.sleep", no_sleep)
    config = GroundTestConfig.load(CONFIG)
    authority = GroundControlAuthorityManager()
    gateway = _TaxiGateway(authority.manager_id)
    with behavior.capture(tmp_path, "test", "G11") as capture:
        assert capture is not None
        result = await G11TaxiExecutor(
            config.g11,
            authority,
            gateway,
            JsonlWriteAudit(tmp_path / "g11.jsonl"),
            gateway.snapshot,
        ).run(_authorization(), _scene(), fingerprint_matches=True)
        behavior.annotation(run_status="PASS")
    assert config.g11.target_distance_m is not None
    assert result.stopped and result.distance_m >= config.g11.target_distance_m
    assert result.maximum_speed_kt < 3.0
    assert result.authority_released
    assert gateway.throttle == 0.0 and gateway.brake == 1.0 and gateway.yaw == 0.0
    phases = [row["name"] for row in _behavior_rows(capture, "tasks.csv")]
    assert {"MOVING", "TURNING", "BRAKING", "STOPPED", "RELEASED"} <= set(phases)
    controls = _behavior_rows(capture, "continuous_controls.csv")
    assert any(row["name"] == "taxi.sample" for row in controls)
    assert any(row["name"] == "control.yaw.set" and row["yaw"] == row["readback_yaw"]
               for row in controls)


@pytest.mark.asyncio
async def test_g11_overspeed_aborts_to_verified_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("digital_pilot.ground_tests.asyncio.sleep", no_sleep)
    config = GroundTestConfig.load(CONFIG)
    authority = GroundControlAuthorityManager()
    gateway = _TaxiGateway(authority.manager_id, overspeed=True)
    executor = G11TaxiExecutor(
        config.g11,
        authority,
        gateway,
        JsonlWriteAudit(tmp_path / "g11-abort.jsonl"),
        gateway.snapshot,
    )
    with pytest.raises(RuntimeError, match="envelope"):
        await executor.run(_authorization(), _scene(), fingerprint_matches=True)
    assert authority.state is GroundAuthorityState.RELEASED
    assert gateway.throttle == 0.0 and gateway.brake == 1.0 and gateway.yaw == 0.0


@pytest.mark.asyncio
async def test_g11_recovery_accepts_engine_arrays_and_verifies_brake(
    tmp_path: Path,
) -> None:
    config = GroundTestConfig.load(CONFIG)
    authority = GroundControlAuthorityManager()
    gateway = _TaxiGateway(authority.manager_id)
    gateway.brake = 0.0
    result = await G11TaxiExecutor(
        config.g11,
        authority,
        gateway,
        JsonlWriteAudit(tmp_path / "recovery.jsonl"),
        gateway.snapshot,
    ).recover_safe_stop(_authorization())
    assert result["throttle"] == 0.0
    assert result["parking_brake"] == 1.0
    assert result["authority_released"] is True
    assert authority.state is GroundAuthorityState.RELEASED

    authority = GroundControlAuthorityManager()
    gateway = _TaxiGateway(authority.manager_id)
    executor = G11TaxiExecutor(
        config.g11,
        authority,
        gateway,
        JsonlWriteAudit(tmp_path / "recovery-invalid.jsonl"),
        gateway.snapshot,
    )
    with pytest.raises(PermissionError, match="authorization"):
        await executor.recover_safe_stop(_authorization(text="bad"))

    authority = GroundControlAuthorityManager()
    gateway = _TaxiGateway(authority.manager_id)
    gateway.forced_groundspeed = 0.1
    executor = G11TaxiExecutor(
        config.g11,
        authority,
        gateway,
        JsonlWriteAudit(tmp_path / "recovery-moving.jsonl"),
        gateway.snapshot,
    )
    with pytest.raises(RuntimeError, match="stationary"):
        await executor.recover_safe_stop(_authorization())
    assert authority.state is GroundAuthorityState.FAULTED


def test_g11_validators_constructor_and_initial_gates(tmp_path: Path) -> None:
    config = GroundTestConfig.load(CONFIG)
    with pytest.raises(ValueError, match="non-negative"):
        TaxiEnvelope.model_validate({**config.g11.model_dump(), "target_distance_m": -1.0})
    with pytest.raises(ValueError, match="abort speed"):
        TaxiEnvelope.model_validate({**config.g11.model_dump(), "abort_speed_kt": 2.0})
    authority = GroundControlAuthorityManager()
    gateway = _TaxiGateway(authority.manager_id)
    with pytest.raises(ValueError, match="not enabled"):
        G11TaxiExecutor(
            config.g11.model_copy(update={"enabled": False}),
            authority,
            gateway,
            JsonlWriteAudit(tmp_path / "disabled"),
            gateway.snapshot,
        )
    with pytest.raises(ValueError, match="capability roots"):
        G11TaxiExecutor(
            config.g11,
            authority,
            _TaxiGateway("other"),
            JsonlWriteAudit(tmp_path / "wrong"),
            gateway.snapshot,
        )
    executor = G11TaxiExecutor(
        config.g11,
        authority,
        gateway,
        JsonlWriteAudit(tmp_path / "gates"),
        gateway.snapshot,
    )
    auth = _authorization()
    base = dict(_snapshot().signals)
    base.update(
        {
            "engine.running": True,
            "ground.speed_mps": 0.0,
            "controls.parking_brake_ratio": 1.0,
            "position.latitude_deg": 30.0,
            "position.longitude_deg": 120.0,
        }
    )
    mutations = (
        ({"engine.running": False}, "engine-running"),
        ({"ground.speed_mps": 1.0}, "stationary"),
        ({"controls.parking_brake_ratio": 0.0}, "parking brake"),
        ({"automation.autopilot_engaged": True}, "autopilot"),
        ({"pilot_input.pitch": 0.1}, "neutral physical"),
    )
    for mutation, message in mutations:
        signals = {**base, **mutation}
        with pytest.raises(PermissionError, match=message):
            executor._assert_initial(_snapshot(signals=signals), auth)
    with pytest.raises(RuntimeError, match="identity"):
        executor._assert_initial(_snapshot(signals=base, aircraft_id="other"), auth)


@pytest.mark.asyncio
async def test_g11_rejects_invalid_authorization_and_scene_before_read(
    tmp_path: Path,
) -> None:
    config = GroundTestConfig.load(CONFIG)
    authority = GroundControlAuthorityManager()
    gateway = _TaxiGateway(authority.manager_id)
    executor = G11TaxiExecutor(
        config.g11,
        authority,
        gateway,
        JsonlWriteAudit(tmp_path / "early"),
        gateway.snapshot,
    )
    with pytest.raises(PermissionError, match="authorization"):
        await executor.run(_authorization(text="bad"), _scene(), fingerprint_matches=True)
    with pytest.raises(PermissionError, match="scene"):
        await executor.run(_authorization(), _scene(), fingerprint_matches=False)


def test_ground_configuration_and_executor_reject_invalid_boundaries(tmp_path: Path) -> None:
    invalid = tmp_path / "invalid.yaml"
    invalid.write_text("- not-a-mapping", encoding="utf-8")
    with pytest.raises(ValueError, match="mapping"):
        GroundTestConfig.load(invalid)
    with pytest.raises(ValueError, match="approved"):
        GroundTestConfig.load(CONFIG).g9.model_copy(
            update={"enabled": True, "approval_status": "pending"}
        ).model_validate(
            {
                **GroundTestConfig.load(CONFIG).g9.model_dump(),
                "approval_status": "pending",
            }
        )
    config = GroundTestConfig.load(CONFIG)
    authority = GroundControlAuthorityManager()
    other = GroundControlAuthorityManager()
    with pytest.raises(ValueError, match="capability roots"):
        G9DiscreteExecutor(
            config.g9,
            authority,
            GroundWriteSafetySupervisor({}, {}),
            _MemoryGateway(other.manager_id),
            JsonlWriteAudit(tmp_path / "audit"),
        )
    disabled = config.g9.model_copy(update={"enabled": False})
    with pytest.raises(ValueError, match="not enabled"):
        G9DiscreteExecutor(
            disabled,
            authority,
            GroundWriteSafetySupervisor({}, {}),
            _MemoryGateway(authority.manager_id),
            JsonlWriteAudit(tmp_path / "audit"),
        )
    with pytest.raises(RuntimeError, match="finite scalar"):
        G9DiscreteExecutor._single_value(((1.0, 2.0),))


def test_g10_and_g11_require_complete_approved_limits() -> None:
    config = GroundTestConfig.load(CONFIG)
    assert config.g10.enabled and config.g11.enabled
    with pytest.raises(PermissionError):
        ContinuousAxisSequencer.build(AxisEnvelope())
    with pytest.raises(PermissionError):
        TaxiStateMachine(TaxiEnvelope())
    with pytest.raises(ValueError, match="complete"):
        AxisEnvelope(enabled=True, approval_status="approved")
    with pytest.raises(ValueError, match="complete"):
        TaxiEnvelope(enabled=True, approval_status="approved")


def test_g10_sequence_and_g11_abort_state_machine_with_reviewed_fixture() -> None:
    axis = AxisEnvelope(
        enabled=True,
        approval_status="approved",
        dataref="sim/test/axis",
        readback_signal="test.axis",
        readback_dataref="sim/test/axis",
        ctrl_index=0,
        neutral=0.0,
        step=0.1,
        minimum=-0.2,
        maximum=0.2,
        max_rate_per_s=0.2,
        hold_s=0.5,
        tolerance=0.01,
        deadband=0.01,
        watchdog_s=1.0,
    )
    sequence = ContinuousAxisSequencer.build(axis)
    assert [point.phase for point in sequence] == ["step", "ramp", "hold", "neutral"]
    assert sequence[0].value == pytest.approx(0.05)
    assert sequence[1].duration_s == pytest.approx(0.25)
    taxi = TaxiStateMachine(GroundTestConfig.load(CONFIG).g11)
    taxi.transition(TaxiState.READY)
    taxi.transition(TaxiState.MOVING)
    assert taxi.limits_exceeded(
        speed_kt=4.0, heading_error_deg=0.0, lateral_error_m=0.0, turn_rate_deg_s=0.0
    )
    taxi.transition(TaxiState.ABORTING)
    taxi.transition(TaxiState.STOPPED)
    taxi.transition(TaxiState.RELEASED)
    with pytest.raises(ValueError, match="Unsafe"):
        taxi.transition(TaxiState.MOVING)
    assert taxi.limits_exceeded(
        speed_kt=float("nan"),
        heading_error_deg=0.0,
        lateral_error_m=0.0,
        turn_rate_deg_s=0.0,
    )
    with pytest.raises(ValueError, match="outside"):
        ContinuousAxisSequencer.build(axis.model_copy(update={"step": 1.0}))
    with pytest.raises(ValueError, match="below"):
        AxisEnvelope.model_validate({**axis.model_dump(), "minimum": 1.0, "maximum": 0.0})
