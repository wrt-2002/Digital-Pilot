from __future__ import annotations

import struct
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from digital_pilot.flight_control import (
    PLANEPATH_OVERRIDE_LENGTH,
    ControlledFlightXpcGateway,
    FlightAuthorityState,
    FlightControlAuthorityManager,
    FlightControlIntent,
    FlightEnvelopeSupervisor,
    FlightWritePermit,
    JsonlFlightAudit,
    SignalBand,
    planepath_override_values,
)
from digital_pilot.flight_tests import CompletionPredicate, FlightStageExecutor, FlightTestConfig
from digital_pilot.provenance import FlightSceneBaseline, FlightWriteAuthorization
from digital_pilot.simulator.xpc import XpcConnectionError
from digital_pilot.types import AircraftStateSnapshot, ControlOutput

TEMPLATE = Path("configs/flight_tests/c172sp_steam_g12_g14.template.yaml")


def test_planepath_override_always_writes_complete_array() -> None:
    assert planepath_override_values(False) == (0.0,) * PLANEPATH_OVERRIDE_LENGTH
    assert planepath_override_values(True) == (1.0,) * PLANEPATH_OVERRIDE_LENGTH


def _scene(**updates: object) -> FlightSceneBaseline:
    values: dict[str, object] = {
        "simulator_desktop_only": True,
        "aircraft_id": "xplane11.laminar.c172sp.steam",
        "airport_icao": "TEST",
        "runway_id": "09",
        "checkpoint_id": "cp",
        "scenario_id": "scenario",
        "scenario_version": "1.0.0",
        "weather_profile_id": "weather",
        "payload_profile_id": "payload",
        "center_of_gravity_profile_id": "cg",
        "failure_profile_id": "none",
        "multiplayer_disabled": True,
        "external_systems_disconnected": True,
        "no_control_conflict": True,
        "emergency_stop_ready": True,
        "operator_monitoring": True,
        "emergency_stop_method": "operator button",
    }
    values.update(updates)
    return FlightSceneBaseline.model_validate(values)


def _authorization(scene: FlightSceneBaseline | None = None) -> FlightWriteAuthorization:
    actual = scene or _scene()
    return FlightWriteAuthorization(
        run_id="run",
        basis="standing_instruction",
        standing_instruction="continue isolated simulator tests",
        received_at=datetime.now(UTC),
        allowed_stages=("G12", "G13", "G14"),
        aircraft_id=actual.aircraft_id,
        scene=actual,
    )


def _snapshot(speed: float, *, sequence: int = 1, **updates: object) -> AircraftStateSnapshot:
    values: dict[str, object] = {
        "timestamp": datetime.now(UTC),
        "sequence": sequence,
        "request_sequence": sequence,
        "simulator_time_s": float(sequence),
        "aircraft_id": "xplane11.laminar.c172sp.steam",
        "aircraft_identity_token": "c172",
        "signals": {
            "airspeed.indicated_kt": speed,
            "automation.autopilot_engaged": False,
        },
        "source": "fixture",
    }
    values.update(updates)
    return AircraftStateSnapshot.model_validate(values)


def _phase(case_id: str, kind: str, *, seed: int = 1) -> dict[str, object]:
    return {
        "case_id": case_id,
        "stage": "G12",
        "kind": kind,
        "random_seed": seed,
        "checkpoint_id": "cp",
        "failure_profile_id": "none",
        "phases": [
            {
                "phase_id": "accelerate",
                "control": {
                    "pitch": 0.1,
                    "roll": 0.0,
                    "yaw": 0.0,
                    "throttle": 0.5,
                    "source_key": "review/control",
                },
                "completion": {
                    "signal": "airspeed.indicated_kt",
                    "operator": "at_least",
                    "target": 2.0,
                    "tolerance": 0.1,
                    "source_key": "review/target",
                },
                "state_envelope": {
                    "airspeed.indicated_kt": {
                        "minimum": 0.0,
                        "maximum": 10.0,
                        "unit": "kt",
                        "source_key": "review/envelope",
                    }
                },
                "maximum_steps": 2,
                "sample_period_s": 0.01,
            }
        ],
        "abort_plan": {
            "plan_id": "reject",
            "controls": [
                {
                    "pitch": 0.0,
                    "roll": 0.0,
                    "yaw": 0.0,
                    "throttle": 0.0,
                    "source_key": "review/abort",
                }
            ],
            "readback_tolerance": 0.01,
            "source_key": "review/abort",
        },
    }


def _config() -> FlightTestConfig:
    approval = {
        "status": "approved",
        "reviewed_by": "independent-reviewer",
        "reviewed_at": datetime.now(UTC).isoformat(),
        "evidence": "review-record",
    }
    output = {
        name: {
            "minimum": 0.0 if name == "throttle" else -0.5,
            "maximum": 1.0 if name == "throttle" else 0.5,
            "unit": "ratio",
            "source_key": f"review/{name}",
            "max_rate_per_s": 1.0,
        }
        for name in ("pitch", "roll", "yaw", "throttle")
    }
    return FlightTestConfig.model_validate(
        {
            "schema_version": "1.0",
            "config_id": "test",
            "version": "1.0.0",
            "aircraft_id": "xplane11.laminar.c172sp.steam",
            "scene_id": "scenario",
            "scene_version": "1.0.0",
            "approval": approval,
            "output_envelope": output,
            "readback_datarefs": ["pitch", "roll", "yaw", "throttle"],
            "readback_tolerance": 0.01,
            "max_snapshot_age_s": 0.5,
            "max_sim_time_step_s": 2.0,
            "lease_ttl_s": 30.0,
            "g12": {
                "enabled": True,
                "approval": approval,
                "cases": [
                    _phase("nominal", "nominal"),
                    _phase("reject", "rejected_takeoff"),
                    _phase("wind", "disturbance"),
                ],
            },
            "g13": {"enabled": False, "approval": {"status": "pending"}, "cases": []},
            "g14": {"enabled": False, "approval": {"status": "pending"}, "cases": []},
        }
    )


class _Gateway:
    def __init__(self, manager_id: str, *, mismatch: bool = False) -> None:
        self.manager_id = manager_id
        self.values = (0.0, 0.0, 0.0, 0.0)
        self.writes = 0
        self.mismatch = mismatch

    async def write_controls(self, permit: object, output: ControlOutput) -> None:
        values = (output.pitch, output.roll, output.yaw, output.throttle or 0.0)
        permit.consume(values, self.manager_id)  # type: ignore[attr-defined]
        self.values = values
        self.writes += 1

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        assert len(datarefs) == 4
        offset = 0.25 if self.mismatch else 0.0
        return tuple((value + offset,) for value in self.values)


def test_pending_flight_template_loads_but_cannot_construct_executor(tmp_path: Path) -> None:
    config = FlightTestConfig.load(TEMPLATE)
    assert not config.approval.valid and not config.g12.enabled
    authority = FlightControlAuthorityManager()
    gateway = _Gateway(authority.manager_id)

    async def must_not_read() -> AircraftStateSnapshot:
        pytest.fail("must not read")

    with pytest.raises(ValueError, match="not enabled"):
        FlightStageExecutor(
            config,
            "G12",
            authority,
            gateway,
            JsonlFlightAudit(tmp_path / "audit.jsonl"),
            must_not_read,
        )


def test_approved_config_requires_mandatory_cases_and_two_g14_seeds() -> None:
    data = _config().model_dump(mode="json")
    data["g12"]["cases"] = data["g12"]["cases"][:1]
    with pytest.raises(ValueError, match="mandatory cases"):
        FlightTestConfig.model_validate(data)


def test_flight_config_rejects_unreviewed_mismatched_and_unsourced_contracts() -> None:
    data = _config().model_dump(mode="json")
    data["output_envelope"].pop("yaw")
    with pytest.raises(ValueError, match="pitch, roll, yaw"):
        FlightTestConfig.model_validate(data)
    data = _config().model_dump(mode="json")
    data["output_envelope"]["pitch"]["max_rate_per_s"] = None
    with pytest.raises(ValueError, match="rate limit"):
        FlightTestConfig.model_validate(data)
    data = _config().model_dump(mode="json")
    data["approval"] = {"status": "pending"}
    with pytest.raises(ValueError, match="requires configuration"):
        FlightTestConfig.model_validate(data)
    data = _config().model_dump(mode="json")
    data["g12"]["cases"][0]["stage"] = "G13"
    with pytest.raises(ValueError, match="another stage"):
        FlightTestConfig.model_validate(data)
    data = _config().model_dump(mode="json")
    data["g12"]["cases"][0]["kind"] = "landing"
    with pytest.raises(ValueError, match="case kind"):
        FlightTestConfig.model_validate(data)


def test_g14_requires_two_nominal_seeds() -> None:
    data = _config().model_dump(mode="json")
    data["g12"]["enabled"] = False
    full_a = _phase("full-a", "nominal")
    full_b = _phase("full-b", "nominal")
    abnormal = _phase("abnormal", "nominal")
    for case, kind in (
        (full_a, "full_mission"),
        (full_b, "full_mission"),
        (abnormal, "abnormal_mission"),
    ):
        case["stage"] = "G14"
        case["kind"] = kind
    data["g14"] = {
        "enabled": True,
        "approval": data["approval"],
        "cases": [full_a, full_b, abnormal],
    }
    with pytest.raises(ValueError, match="distinct nominal"):
        FlightTestConfig.model_validate(data)


def test_completion_predicates_cover_all_operators_and_missing_signal() -> None:
    snapshot = _snapshot(5)
    assert not CompletionPredicate(
        signal="missing",
        operator="within",
        target=5,
        tolerance=0.1,
        source_key="review",
    ).evaluate(snapshot)
    for operator in ("at_most", "within"):
        assert CompletionPredicate(
            signal="airspeed.indicated_kt",
            operator=operator,
            target=5,
            tolerance=0.1,
            source_key="review",
        ).evaluate(snapshot)
    data = _config().model_dump(mode="json")
    data["g12"]["enabled"] = False
    data["g14"] = {
        "enabled": True,
        "approval": data["approval"],
        "cases": [],
    }
    with pytest.raises(ValueError, match="mandatory cases"):
        FlightTestConfig.model_validate(data)


def test_flight_authorization_scene_digest_and_permit_are_bound() -> None:
    scene = _scene()
    authorization = _authorization(scene)
    assert authorization.valid and scene.all_confirmed and len(scene.immutable_digest) == 64
    invalid = authorization.model_copy(update={"standing_instruction": None})
    assert not invalid.valid
    manager = FlightControlAuthorityManager()
    lease = manager.request_lease(authorization, "G12", ttl_s=1.0, max_writes=1)
    assert lease.scene_digest == scene.immutable_digest
    output = ControlOutput(control_model_id="test", pitch=0, roll=0, yaw=0, throttle=0)
    permit = manager.issue_permit(output)
    permit.consume((0.0, 0.0, 0.0, 0.0), manager.manager_id)
    with pytest.raises(PermissionError, match="already"):
        permit.consume((0.0, 0.0, 0.0, 0.0), manager.manager_id)
    manager.release()
    assert manager.state is FlightAuthorityState.RELEASED


def test_flight_supervisor_accepts_reviewed_state_and_fails_closed() -> None:
    band = SignalBand(minimum=0, maximum=10, unit="kt", source_key="review")
    output_bands = {
        name: SignalBand(
            minimum=0 if name == "throttle" else -0.5,
            maximum=1 if name == "throttle" else 0.5,
            unit="ratio",
            source_key="review",
            max_rate_per_s=1.0,
        )
        for name in ("pitch", "roll", "yaw", "throttle")
    }
    supervisor = FlightEnvelopeSupervisor(
        {"airspeed.indicated_kt": band},
        output_bands,
        max_snapshot_age_s=0.5,
        max_sim_time_step_s=2.0,
    )
    authorization = _authorization()
    output = ControlOutput(control_model_id="test", pitch=0.1, roll=0, yaw=0, throttle=0.5)
    intent = FlightControlIntent(
        run_id="run",
        stage="G12",
        phase_id="phase",
        requested_output=output,
        upstream_intent_id="intent",
        telemetry_id="telemetry",
        simulator_time_s=1,
    )
    assert supervisor.review(
        intent,
        _snapshot(1),
        authorization,
        authorization.scene,
        fingerprint_matches=True,
        telemetry_healthy=True,
        conflict_detected=False,
    ).allowed
    stale = _snapshot(
        20,
        sequence=2,
        timestamp=datetime.now(UTC) - timedelta(seconds=2),
        aircraft_id="other",
    )
    decision = supervisor.review(
        intent.model_copy(update={"requested_output": output.model_copy(update={"pitch": 0.9})}),
        stale,
        authorization,
        _scene(runway_id="27"),
        fingerprint_matches=False,
        telemetry_healthy=False,
        conflict_detected=True,
    )
    assert not decision.allowed and decision.abort_required and len(decision.reasons) >= 7


def test_hess_output_uses_existing_envelope_conflict_and_autopilot_guards() -> None:
    state_bands = {
        "airspeed.indicated_kt": SignalBand(
            minimum=0.0, maximum=10.0, unit="kt", source_key="review"
        )
    }
    output_bands = {
        name: SignalBand(
            minimum=0.0 if name == "throttle" else -0.5,
            maximum=1.0 if name == "throttle" else 0.5,
            unit="ratio",
            source_key="review",
            max_rate_per_s=0.1,
        )
        for name in ("pitch", "roll", "yaw", "throttle")
    }
    supervisor = FlightEnvelopeSupervisor(
        state_bands,
        output_bands,
        max_snapshot_age_s=0.5,
        max_sim_time_step_s=2.0,
    )
    authorization = _authorization()
    output = ControlOutput(
        control_model_id="hess",
        pitch=0.05,
        roll=0.0,
        yaw=0.0,
        throttle=0.5,
        metadata={"axis_ownership": {"pitch": "hess"}},
    )
    intent = FlightControlIntent(
        run_id="run",
        stage="G12",
        phase_id="CLIMB",
        requested_output=output,
        upstream_intent_id="intent-hess",
        telemetry_id="telemetry-hess",
        simulator_time_s=1.0,
    )

    accepted = supervisor.review(
        intent,
        _snapshot(1.0),
        authorization,
        authorization.scene,
        fingerprint_matches=True,
        telemetry_healthy=True,
        conflict_detected=False,
    )
    assert accepted.allowed and accepted.output is output

    rate_limited = supervisor.review(
        intent.model_copy(
            update={
                "requested_output": output.model_copy(update={"pitch": 0.4}),
                "simulator_time_s": 2.0,
            }
        ),
        _snapshot(1.0, sequence=2),
        authorization,
        authorization.scene,
        fingerprint_matches=True,
        telemetry_healthy=True,
        conflict_detected=False,
    )
    assert not rate_limited.allowed
    assert "control rate outside approved envelope: pitch" in rate_limited.reasons

    guarded = FlightEnvelopeSupervisor(
        state_bands,
        output_bands,
        max_snapshot_age_s=0.5,
        max_sim_time_step_s=2.0,
    ).review(
        intent,
        _snapshot(
            1.0,
            signals={
                "airspeed.indicated_kt": 1.0,
                "automation.autopilot_engaged": True,
            },
        ),
        authorization,
        authorization.scene,
        fingerprint_matches=True,
        telemetry_healthy=True,
        conflict_detected=True,
    )
    assert not guarded.allowed and guarded.abort_required
    assert "autopilot is not verified disengaged" in guarded.reasons
    assert "mutual-control conflict detected" in guarded.reasons


def test_non_finite_hess_output_is_rejected_before_safety_review() -> None:
    with pytest.raises(ValueError):
        ControlOutput(
            control_model_id="hess",
            pitch=float("nan"),
            roll=0.0,
            yaw=0.0,
            throttle=0.5,
        )


@pytest.mark.asyncio
async def test_executor_passes_with_independent_readback_and_releases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("digital_pilot.flight_tests.asyncio.sleep", no_sleep)
    snapshots = iter((_snapshot(0, sequence=1), _snapshot(2, sequence=2)))

    async def read_snapshot() -> AircraftStateSnapshot:
        return next(snapshots)

    config = _config()
    authority = FlightControlAuthorityManager()
    gateway = _Gateway(authority.manager_id)
    audit_path = tmp_path / "audit.jsonl"
    result = await FlightStageExecutor(
        config,
        "G12",
        authority,
        gateway,
        JsonlFlightAudit(audit_path),
        read_snapshot,
    ).run_case(
        "nominal",
        _authorization(),
        _scene(),
        fingerprint_matches=True,
    )
    assert result.status == "PASS" and result.writes == 1 and result.authority_released
    assert authority.state is FlightAuthorityState.RELEASED
    assert '"sent":true' in audit_path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_executor_uses_reviewed_abort_on_envelope_breach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("digital_pilot.flight_tests.asyncio.sleep", no_sleep)

    async def read_snapshot() -> AircraftStateSnapshot:
        return _snapshot(20)

    config = _config()
    authority = FlightControlAuthorityManager()
    gateway = _Gateway(authority.manager_id)
    result = await FlightStageExecutor(
        config,
        "G12",
        authority,
        gateway,
        JsonlFlightAudit(tmp_path / "abort.jsonl"),
        read_snapshot,
    ).run_case(
        "nominal",
        _authorization(),
        _scene(),
        fingerprint_matches=True,
    )
    assert result.status == "ABORTED" and result.abort_executed
    assert gateway.values == (0.0, 0.0, 0.0, 0.0)
    assert authority.state is FlightAuthorityState.RELEASED


@pytest.mark.asyncio
async def test_executor_faults_when_write_readback_and_abort_both_fail(tmp_path: Path) -> None:
    snapshots = iter((_snapshot(0, sequence=1), _snapshot(0, sequence=2)))

    async def read_snapshot() -> AircraftStateSnapshot:
        return next(snapshots)

    config = _config()
    authority = FlightControlAuthorityManager()
    gateway = _Gateway(authority.manager_id, mismatch=True)
    with pytest.raises(RuntimeError, match="readback"):
        await FlightStageExecutor(
            config,
            "G12",
            authority,
            gateway,
            JsonlFlightAudit(tmp_path / "mismatch.jsonl"),
            read_snapshot,
        ).run_case(
            "nominal",
            _authorization(),
            _scene(),
            fingerprint_matches=True,
        )
    assert authority.state is FlightAuthorityState.FAULTED


@pytest.mark.asyncio
async def test_executor_preconditions_and_phase_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("digital_pilot.flight_tests.asyncio.sleep", no_sleep)

    snapshots = iter((_snapshot(0, sequence=1), _snapshot(0, sequence=2)))

    async def read_snapshot() -> AircraftStateSnapshot:
        return next(snapshots)

    config = _config()
    authority = FlightControlAuthorityManager()
    gateway = _Gateway(authority.manager_id)
    executor = FlightStageExecutor(
        config,
        "G12",
        authority,
        gateway,
        JsonlFlightAudit(tmp_path / "timeout.jsonl"),
        read_snapshot,
    )
    with pytest.raises(KeyError, match="Unknown"):
        await executor.run_case("missing", _authorization(), _scene(), fingerprint_matches=True)
    wrong_aircraft = _authorization().model_copy(update={"aircraft_id": "other"})
    with pytest.raises(PermissionError, match="aircraft"):
        await executor.run_case("nominal", wrong_aircraft, _scene(), fingerprint_matches=True)
    with pytest.raises(PermissionError, match="scene version"):
        await executor.run_case(
            "nominal", _authorization(), _scene(scenario_version="2.0"), fingerprint_matches=True
        )
    with pytest.raises(PermissionError, match="checkpoint"):
        await executor.run_case(
            "nominal", _authorization(), _scene(checkpoint_id="other"), fingerprint_matches=True
        )
    with pytest.raises(PermissionError, match="failure profile"):
        await executor.run_case(
            "nominal",
            _authorization(),
            _scene(failure_profile_id="engine"),
            fingerprint_matches=True,
        )
    result = await executor.run_case(
        "nominal", _authorization(), _scene(), fingerprint_matches=True
    )
    assert result.status == "ABORTED" and result.writes == 3


def test_executor_rejects_mismatched_capability_and_bad_readbacks(tmp_path: Path) -> None:
    config = _config()
    authority = FlightControlAuthorityManager()

    async def unused_reader() -> AircraftStateSnapshot:
        pytest.fail("unused")

    with pytest.raises(ValueError, match="capability roots"):
        FlightStageExecutor(
            config,
            "G12",
            authority,
            _Gateway("other"),
            JsonlFlightAudit(tmp_path / "bad.jsonl"),
            unused_reader,
        )
    with pytest.raises(RuntimeError, match="empty"):
        FlightStageExecutor._single(())
    with pytest.raises(RuntimeError, match="non-finite"):
        FlightStageExecutor._single((float("nan"),))


def test_flight_permit_expiry_mismatch_and_authority_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [10.0]
    monkeypatch.setattr("digital_pilot.flight_control.time.monotonic", lambda: clock[0])
    permit = FlightWritePermit(
        permit_id="permit",
        lease_id="lease",
        manager_id="manager",
        run_id="run",
        stage="G12",
        scene_digest="digest",
        values=(0.0, 0.0, 0.0, 0.0),
        expires_monotonic_s=11.0,
    )
    with pytest.raises(PermissionError, match="match"):
        permit.consume((0.1, 0.0, 0.0, 0.0), "manager")
    clock[0] = 12.0
    with pytest.raises(PermissionError, match="expired"):
        permit.consume((0.0, 0.0, 0.0, 0.0), "manager")

    invalid = _authorization().model_copy(update={"standing_instruction": None})
    manager = FlightControlAuthorityManager()
    with pytest.raises(PermissionError, match="authorization"):
        manager.request_lease(invalid, "G12", ttl_s=1, max_writes=1)
    with pytest.raises(PermissionError, match="lease is present"):
        _ = manager.active_run_id
    with pytest.raises(PermissionError, match="lease is present"):
        _ = manager.active_scene_digest


def test_flight_authority_limits_exhaustion_watchdogs_and_terminal_states(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [20.0]
    monkeypatch.setattr("digital_pilot.flight_control.time.monotonic", lambda: clock[0])
    output = ControlOutput(control_model_id="test", pitch=0, roll=0, yaw=0, throttle=None)
    manager = FlightControlAuthorityManager()
    with pytest.raises(ValueError, match="lease limits"):
        manager.request_lease(_authorization(), "G12", ttl_s=601, max_writes=1)
    manager = FlightControlAuthorityManager()
    manager.request_lease(_authorization(), "G12", ttl_s=1, max_writes=1)
    assert manager.issue_permit(output).values[-1] == -998.0
    with pytest.raises(PermissionError, match="exhausted"):
        manager.issue_permit(output)
    manager = FlightControlAuthorityManager()
    manager.request_lease(_authorization(), "G12", ttl_s=1, max_writes=2)
    clock[0] = 22.0
    with pytest.raises(PermissionError, match="watchdog"):
        manager.issue_permit(output)
    manager = FlightControlAuthorityManager()
    with pytest.raises(PermissionError, match="releasable"):
        manager.release()
    with pytest.raises(PermissionError, match="active"):
        manager.begin_abort("none")
    manager.fault("fault")
    assert manager.state is FlightAuthorityState.FAULTED
    manager.emergency_stop("operator")
    assert manager.state.value == FlightAuthorityState.EMERGENCY_STOPPED.value


def test_abort_watchdog_and_repeated_lease_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [30.0]
    monkeypatch.setattr("digital_pilot.flight_control.time.monotonic", lambda: clock[0])
    manager = FlightControlAuthorityManager()
    manager.request_lease(_authorization(), "G12", ttl_s=1, max_writes=2)
    with pytest.raises(PermissionError, match="unavailable"):
        manager.request_lease(_authorization(), "G12", ttl_s=1, max_writes=2)
    manager.begin_abort("test")
    clock[0] = 32.0
    output = ControlOutput(control_model_id="test", pitch=0, roll=0, yaw=0, throttle=0)
    with pytest.raises(PermissionError, match="during abort"):
        manager.issue_permit(output)


class _Socket:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.packet: bytes | None = None

    def __enter__(self) -> _Socket:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def settimeout(self, timeout: float) -> None:
        assert timeout == 0.25

    def sendto(self, packet: bytes, address: tuple[str, int]) -> None:
        if self.fail:
            raise OSError("offline")
        assert address == ("127.0.0.1", 49009)
        self.packet = packet


@pytest.mark.asyncio
async def test_controlled_flight_gateway_consumes_capability_and_builds_ctrl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = FlightControlAuthorityManager()
    manager.request_lease(_authorization(), "G12", ttl_s=1, max_writes=1)
    output = ControlOutput(control_model_id="test", pitch=0.1, roll=0, yaw=0, throttle=0.5)
    permit = manager.issue_permit(output)
    gateway = ControlledFlightXpcGateway(manager.manager_id)
    packets: list[bytes] = []
    monkeypatch.setattr(gateway, "_write_packet_sync", packets.append)
    await gateway.write_controls(permit, output)
    assert packets and packets[0].startswith(b"CTRL\x00")

    async def read(refs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        assert refs == ("a",)
        return ((1.0,),)

    monkeypatch.setattr(gateway._reader, "read_datarefs", read)
    assert await gateway.read_datarefs(("a",)) == ((1.0,),)


@pytest.mark.asyncio
async def test_controlled_flight_gateway_gates_starter_begin_and_end_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = FlightControlAuthorityManager()
    manager.request_lease(_authorization(), "G12", ttl_s=1, max_writes=2)
    gateway = ControlledFlightXpcGateway(manager.manager_id)
    packets: list[bytes] = []
    monkeypatch.setattr(gateway, "_write_packet_sync", packets.append)
    command = "sim/starters/engage_starter_1"
    begin = manager.issue_command_permit(command, "begin")
    end = manager.issue_command_permit(command, "end")
    await gateway.write_command(begin, command, "begin")
    await gateway.write_command(end, command, "end")
    assert packets[0].startswith(b"BCOM\x00")
    assert packets[1].startswith(b"ECOM\x00")
    with pytest.raises(PermissionError, match="already been consumed"):
        await gateway.write_command(begin, command, "begin")


@pytest.mark.asyncio
async def test_controlled_flight_gateway_gates_xpc_121_legacy_posi(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = FlightControlAuthorityManager()
    manager.request_lease(_authorization(), "G13", ttl_s=1, max_writes=1)
    values = (43.4351458, -80.4571142, 548.64, 0.0, 0.0, 64.8, 1.0)
    permit = manager.issue_position_permit(values)
    gateway = ControlledFlightXpcGateway(manager.manager_id)
    packets: list[bytes] = []
    monkeypatch.setattr(gateway, "_write_packet_sync", packets.append)
    await gateway.write_position(permit, values)
    assert len(packets[0]) == struct.calcsize("<4sxB7f")
    unpacked = struct.unpack("<4sxB7f", packets[0])
    assert unpacked[0] == b"POSI"
    assert unpacked[1] == 0
    assert unpacked[2:] == pytest.approx(values)
    with pytest.raises(PermissionError, match="already been consumed"):
        await gateway.write_position(permit, values)


def test_controlled_flight_socket_wraps_network_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    gateway = ControlledFlightXpcGateway("manager")
    socket_ok = _Socket()
    monkeypatch.setattr("digital_pilot.flight_control.socket.socket", lambda *_: socket_ok)
    gateway._write_packet_sync(b"CTRL\x00packet")
    assert socket_ok.packet == b"CTRL\x00packet"
    monkeypatch.setattr("digital_pilot.flight_control.socket.socket", lambda *_: _Socket(fail=True))
    with pytest.raises(XpcConnectionError, match="Controlled flight"):
        gateway._write_packet_sync(b"CTRL\x00packet")


def test_flight_envelope_requires_sources_rates_and_limits_control_changes() -> None:
    valid_state = {
        "airspeed.indicated_kt": SignalBand(minimum=0, maximum=10, unit="kt", source_key="review")
    }
    no_rate = {
        name: SignalBand(
            minimum=0 if name == "throttle" else -1,
            maximum=1,
            unit="ratio",
            source_key="review",
        )
        for name in ("pitch", "roll", "yaw", "throttle")
    }
    with pytest.raises(ValueError, match="state and output"):
        FlightEnvelopeSupervisor({}, no_rate, max_snapshot_age_s=1, max_sim_time_step_s=1)
    with pytest.raises(ValueError, match="rate limit"):
        FlightEnvelopeSupervisor(valid_state, no_rate, max_snapshot_age_s=1, max_sim_time_step_s=1)
    invalid = {"bad": SignalBand(minimum=1, maximum=0, unit="x", source_key="review")}
    with pytest.raises(ValueError, match="invalid"):
        FlightEnvelopeSupervisor(invalid, no_rate, max_snapshot_age_s=1, max_sim_time_step_s=1)

    output_bands = {
        name: band.model_copy(update={"max_rate_per_s": 0.1}) for name, band in no_rate.items()
    }
    supervisor = FlightEnvelopeSupervisor(
        valid_state, output_bands, max_snapshot_age_s=1, max_sim_time_step_s=2
    )
    authorization = _authorization()
    base = ControlOutput(control_model_id="test", pitch=0, roll=0, yaw=0, throttle=0)
    intent = FlightControlIntent(
        run_id="run",
        stage="G12",
        phase_id="phase",
        requested_output=base,
        upstream_intent_id="i",
        telemetry_id="t",
        simulator_time_s=1,
    )
    assert supervisor.review(
        intent,
        _snapshot(1),
        authorization,
        authorization.scene,
        fingerprint_matches=True,
        telemetry_healthy=True,
        conflict_detected=False,
    ).allowed
    changed = intent.model_copy(
        update={"requested_output": base.model_copy(update={"pitch": 0.5}), "simulator_time_s": 2}
    )
    decision = supervisor.review(
        changed,
        _snapshot(1, sequence=2),
        authorization,
        authorization.scene,
        fingerprint_matches=True,
        telemetry_healthy=True,
        conflict_detected=False,
    )
    assert not decision.allowed and any("control rate" in item for item in decision.reasons)
