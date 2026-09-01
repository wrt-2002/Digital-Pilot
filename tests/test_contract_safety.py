from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from digital_pilot.control.models import (
    ControlModelLayer,
    ControlModelRegistry,
    ExternalControlModelAdapter,
)
from digital_pilot.motor.module import (
    ContinuousActionExecutor,
    DiscreteActionExecutor,
    DiscreteActionRequest,
    MotorModule,
    MotorTimingModel,
)
from digital_pilot.safety import (
    AircraftStateContinuityMonitor,
    AuthorityState,
    Compatibility,
    ControlAuthorityManager,
    ControlConflictDetector,
)
from digital_pilot.simulator.adapter import AircraftPackage
from digital_pilot.telemetry import CompositeTelemetry, InMemoryTelemetry, TelemetryEvent
from digital_pilot.types import (
    AircraftStateSnapshot,
    FlightGuidanceCommand,
    GuidanceTarget,
    RunMode,
)

AIRCRAFT = Path("configs/aircraft/xplane11.laminar.c172sp.steam")


def _copy_package(tmp_path: Path) -> Path:
    target = tmp_path / "aircraft"
    shutil.copytree(AIRCRAFT, target)
    return target


def test_aircraft_package_contract_rejects_mutations(tmp_path: Path) -> None:
    root = _copy_package(tmp_path)
    manifest = yaml.safe_load((root / "manifest.yaml").read_text(encoding="utf-8"))
    manifest["schema_version"] = "999"
    (root / "manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="schema_version"):
        AircraftPackage.load(root)

    root = _copy_package(tmp_path / "duplicate")
    objects = yaml.safe_load((root / "perceptual_objects.yaml").read_text(encoding="utf-8"))
    objects["objects"].append(dict(objects["objects"][0]))
    (root / "perceptual_objects.yaml").write_text(yaml.safe_dump(objects), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate perceptual object"):
        AircraftPackage.load(root)

    root = _copy_package(tmp_path / "unit")
    units = yaml.safe_load((root / "units.yaml").read_text(encoding="utf-8"))
    units["airspeed.indicated_kt"] = "kilogram"
    (root / "units.yaml").write_text(yaml.safe_dump(units), encoding="utf-8")
    with pytest.raises(ValueError, match="unit"):
        AircraftPackage.load(root)


def _snapshot(sequence: int, sim_time: float, aircraft: str = "c172") -> AircraftStateSnapshot:
    return AircraftStateSnapshot(
        timestamp=datetime.now(UTC),
        sequence=sequence,
        request_sequence=sequence,
        simulator_time_s=sim_time,
        aircraft_id=aircraft,
        aircraft_identity_token=aircraft,
        signals={"attitude.pitch_deg": 0.0},
        source="fixture",
    )


def test_state_continuity_rejects_reorder_time_regression_stale_and_aircraft_change() -> None:
    monitor = AircraftStateContinuityMonitor(max_wall_age_s=2.0)
    monitor.observe(_snapshot(1, 10.0))
    with pytest.raises(ValueError, match="sequence"):
        monitor.observe(_snapshot(1, 11.0))

    monitor = AircraftStateContinuityMonitor()
    monitor.observe(_snapshot(1, 10.0))
    with pytest.raises(ValueError, match="time regressed"):
        monitor.observe(_snapshot(2, 9.0))

    monitor = AircraftStateContinuityMonitor()
    monitor.observe(_snapshot(1, 10.0))
    with pytest.raises(ValueError, match="identity changed"):
        monitor.observe(_snapshot(2, 11.0, "other"))

    stale = _snapshot(1, 10.0).model_copy(
        update={"timestamp": datetime.now(UTC) - timedelta(seconds=3)}
    )
    with pytest.raises(ValueError, match="stale"):
        AircraftStateContinuityMonitor(max_wall_age_s=2.0).observe(stale)

    stale_signals = _snapshot(1, 10.0).model_copy(
        update={"stale_signals": frozenset({"attitude.pitch_deg"})}
    )
    with pytest.raises(ValueError, match="stale signals"):
        AircraftStateContinuityMonitor().observe(stale_signals)

    monitor = AircraftStateContinuityMonitor(max_sim_time_step_s=5.0)
    monitor.observe(_snapshot(1, 10.0))
    with pytest.raises(ValueError, match="jumped"):
        monitor.observe(_snapshot(2, 20.0))

    monitor = AircraftStateContinuityMonitor()
    monitor.observe(_snapshot(1, 10.0))
    repeated_request = _snapshot(2, 11.0).model_copy(update={"request_sequence": 1})
    with pytest.raises(ValueError, match="Request sequence"):
        monitor.observe(repeated_request)


def test_authority_conflict_emergency_stop_and_control_fallback() -> None:
    compatibility = Compatibility(
        aircraft_ok=True, sop_ok=True, rule_set_ok=True, control_model_ok=True
    )
    authority = ControlAuthorityManager()
    assert authority.authorize(RunMode.SHADOW, compatibility)
    assert authority.state is AuthorityState.SHADOW_ACTIVE
    detector = ControlConflictDetector(input_threshold=0.05, persistence_s=0.0)
    assert detector.observe(True, (0.1, 0.0, 0.0), datetime.now(UTC))
    authority.revoke("autopilot/manual-input conflict")
    assert not authority.authorize(RunMode.SHADOW, compatibility)

    authority = ControlAuthorityManager()
    assert not authority.authorize(
        RunMode.SHADOW, compatibility.model_copy(update={"aircraft_ok": False})
    )
    assert authority.state is AuthorityState.REVOKED
    authority = ControlAuthorityManager()
    authority.fault("control model")
    assert authority.state is AuthorityState.FAULTED
    authority.emergency_stop("operator")
    assert authority.state.value == AuthorityState.EMERGENCY_STOPPED.value

    detector = ControlConflictDetector(input_threshold=0.05, persistence_s=0.2)
    now = datetime.now(UTC)
    assert not detector.observe(False, (1.0, 0.0, 0.0), now)
    assert not detector.observe(True, (0.1, 0.0, 0.0), now)
    assert detector.observe(True, (0.1, 0.0, 0.0), now + timedelta(seconds=0.2))

    memory = InMemoryTelemetry()
    motor = MotorModule(
        MotorTimingModel(), DiscreteActionExecutor(), ContinuousActionExecutor(), memory, "run"
    )
    motor.emergency_stop("operator")
    with pytest.raises(RuntimeError, match="emergency-stopped"):
        motor.execute_discrete(
            DiscreteActionRequest(
                semantic_control="electrical.master",
                target_state=True,
                verification_signal="electrical.master",
                reason="test",
                source_rule_id="rule",
                sop_step_id="step",
            )
        )

    registry = ControlModelRegistry()
    registry.register(ExternalControlModelAdapter(lambda *_: (_ for _ in ()).throw(RuntimeError())))
    result = ControlModelLayer(registry).compute(
        "external_adapter",
        "1.0.0",
        FlightGuidanceCommand(
            target=GuidanceTarget(pitch_deg=1.0), reason="test", source_rule_id="rule"
        ),
        _snapshot(1, 1.0),
    )
    assert result.control_model_id == "null"
    assert result.pitch == result.roll == result.yaw == 0.0
    assert result.metadata["fallback_from"] == "external_adapter"


def test_control_layer_keeps_two_argument_model_compatibility() -> None:
    class LegacyTwoArgumentModel:
        control_model_id = "legacy_two_argument"
        version = "1.0.0"

        def compute(
            self,
            command: FlightGuidanceCommand,
            snapshot: AircraftStateSnapshot,
        ) -> object:
            del command, snapshot
            from digital_pilot.types import ControlOutput

            return ControlOutput(
                control_model_id=self.control_model_id,
                pitch=0.1,
                roll=0.0,
                yaw=0.0,
            )

    registry = ControlModelRegistry()
    registry.register(LegacyTwoArgumentModel())  # type: ignore[arg-type]
    output = ControlModelLayer(registry).compute(
        "legacy_two_argument",
        "1.0.0",
        FlightGuidanceCommand(
            target=GuidanceTarget(pitch_deg=1.0),
            reason="compatibility",
            source_rule_id="test",
        ),
        _snapshot(1, 1.0),
        dt_s=0.1,
    )

    assert output.control_model_id == "legacy_two_argument"


class _BrokenSink:
    def emit(self, event: TelemetryEvent) -> None:
        del event
        raise OSError("disk full")


def test_telemetry_failure_preserves_secondary_evidence() -> None:
    secondary = InMemoryTelemetry()
    telemetry = CompositeTelemetry(_BrokenSink(), secondary)
    event = TelemetryEvent(run_id="run", event_type="test", module="test")
    telemetry.emit(event)
    assert secondary.events == [event]
    assert telemetry.degraded
