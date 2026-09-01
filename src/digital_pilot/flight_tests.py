from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

import yaml
from pydantic import Field, model_validator

from digital_pilot.flight_control import (
    ControlledFlightGateway,
    FlightAuthorityState,
    FlightControlAuthorityManager,
    FlightControlIntent,
    FlightEnvelopeSupervisor,
    FlightStage,
    FlightWriteAuditRecord,
    JsonlFlightAudit,
    SignalBand,
    control_values,
    is_reviewed_source,
)
from digital_pilot.provenance import FlightSceneBaseline, FlightWriteAuthorization
from digital_pilot.types import AircraftStateSnapshot, ControlOutput, FrozenModel


class ReviewApproval(FrozenModel):
    status: Literal["approved", "pending", "rejected"] = "pending"
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    evidence: str | None = None

    @property
    def valid(self) -> bool:
        return (
            self.status == "approved"
            and bool(self.reviewed_by)
            and self.reviewed_at is not None
            and self.reviewed_at.tzinfo is not None
            and self.evidence is not None
            and is_reviewed_source(self.evidence)
        )


class CompletionPredicate(FrozenModel):
    signal: str
    operator: Literal["at_least", "at_most", "within"]
    target: float
    tolerance: float = Field(ge=0.0)
    source_key: str

    def evaluate(self, snapshot: AircraftStateSnapshot) -> bool:
        value = snapshot.signals.get(self.signal)
        if not isinstance(value, int | float) or isinstance(value, bool):
            return False
        numeric = float(value)
        if self.operator == "at_least":
            return numeric >= self.target - self.tolerance
        if self.operator == "at_most":
            return numeric <= self.target + self.tolerance
        return abs(numeric - self.target) <= self.tolerance


class PhaseControl(FrozenModel):
    pitch: float = Field(ge=-1.0, le=1.0)
    roll: float = Field(ge=-1.0, le=1.0)
    yaw: float = Field(ge=-1.0, le=1.0)
    throttle: float = Field(ge=0.0, le=1.0)
    source_key: str

    def as_output(self, phase_id: str) -> ControlOutput:
        return ControlOutput(
            control_model_id="reviewed_flight_test_schedule",
            pitch=self.pitch,
            roll=self.roll,
            yaw=self.yaw,
            throttle=self.throttle,
            metadata={"phase_id": phase_id, "source_key": self.source_key},
        )


class FlightPhase(FrozenModel):
    phase_id: str
    control: PhaseControl
    completion: CompletionPredicate
    state_envelope: dict[str, SignalBand]
    maximum_steps: int = Field(ge=1, le=100_000)
    sample_period_s: float = Field(gt=0.0, le=1.0)

    @model_validator(mode="after")
    def required_envelope(self) -> FlightPhase:
        if self.completion.signal not in self.state_envelope:
            raise ValueError("Completion signal must be protected by the phase envelope")
        if not self.state_envelope or any(not band.valid for band in self.state_envelope.values()):
            raise ValueError("Every phase requires sourced valid state bands")
        return self


class AbortPlan(FrozenModel):
    plan_id: str
    controls: tuple[PhaseControl, ...]
    readback_tolerance: float = Field(ge=0.0, le=0.2)
    source_key: str

    @model_validator(mode="after")
    def controls_required(self) -> AbortPlan:
        if not self.controls:
            raise ValueError("Abort plan must contain at least one reviewed control output")
        return self


CaseKind = Literal[
    "nominal",
    "rejected_takeoff",
    "disturbance",
    "landing",
    "go_around",
    "full_mission",
    "abnormal_mission",
]


class FlightCase(FrozenModel):
    case_id: str
    stage: FlightStage
    kind: CaseKind
    random_seed: int
    checkpoint_id: str
    failure_profile_id: str
    phases: tuple[FlightPhase, ...]
    abort_plan: AbortPlan

    @model_validator(mode="after")
    def phases_required(self) -> FlightCase:
        if not self.phases:
            raise ValueError("Flight case requires at least one phase")
        return self


class FlightStagePlan(FrozenModel):
    enabled: bool = False
    approval: ReviewApproval = ReviewApproval()
    cases: tuple[FlightCase, ...] = ()


class FlightTestConfig(FrozenModel):
    schema_version: Literal["1.0"]
    config_id: str
    version: str
    aircraft_id: str
    scene_id: str
    scene_version: str
    approval: ReviewApproval
    output_envelope: dict[str, SignalBand]
    readback_datarefs: tuple[str, str, str, str]
    readback_tolerance: float = Field(ge=0.0, le=0.2)
    max_snapshot_age_s: float = Field(gt=0.0, le=2.0)
    max_sim_time_step_s: float = Field(gt=0.0, le=10.0)
    lease_ttl_s: float = Field(gt=0.0, le=600.0)
    g12: FlightStagePlan
    g13: FlightStagePlan
    g14: FlightStagePlan

    @classmethod
    def load(cls, path: Path) -> FlightTestConfig:
        value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(value, dict):
            raise ValueError("Flight-test configuration must be a mapping")
        return cls.model_validate(value)

    @model_validator(mode="after")
    def validate_approved_configuration(self) -> FlightTestConfig:
        required_outputs = {"pitch", "roll", "yaw", "throttle"}
        if set(self.output_envelope) != required_outputs:
            raise ValueError("Flight output envelope must define pitch, roll, yaw and throttle")
        if any(not band.valid for band in self.output_envelope.values()):
            raise ValueError("Flight output envelope contains invalid or unsourced values")
        if self.approval.valid and any(
            not is_reviewed_source(band.source_key) for band in self.output_envelope.values()
        ):
            raise ValueError("Approved flight output envelope contains placeholder sources")
        if any(band.max_rate_per_s is None for band in self.output_envelope.values()):
            raise ValueError("Every flight output requires an approved rate limit")
        plans = {"G12": self.g12, "G13": self.g13, "G14": self.g14}
        required_kinds: dict[str, set[str]] = {
            "G12": {"nominal", "rejected_takeoff", "disturbance"},
            "G13": {"landing", "go_around"},
            "G14": {"full_mission", "abnormal_mission"},
        }
        allowed_kinds: dict[str, set[str]] = {
            "G12": {"nominal", "rejected_takeoff", "disturbance"},
            "G13": {"landing", "go_around"},
            "G14": {"full_mission", "abnormal_mission"},
        }
        for stage, plan in plans.items():
            if not plan.enabled:
                continue
            if not self.approval.valid or not plan.approval.valid:
                raise ValueError(f"Enabled {stage} requires configuration and stage approval")
            if any(case.stage != stage for case in plan.cases):
                raise ValueError(f"{stage} contains a case assigned to another stage")
            sources = (
                source
                for case in plan.cases
                for phase in case.phases
                for source in (
                    phase.control.source_key,
                    phase.completion.source_key,
                    case.abort_plan.source_key,
                    *(control.source_key for control in case.abort_plan.controls),
                )
            )
            if any(not is_reviewed_source(source) for source in sources):
                raise ValueError(f"{stage} contains pending or placeholder sources")
            kinds = {case.kind for case in plan.cases}
            if not kinds.issubset(allowed_kinds[stage]):
                raise ValueError(f"{stage} contains a case kind assigned to another stage")
            if not required_kinds[stage].issubset(kinds):
                raise ValueError(f"{stage} is missing mandatory cases")
            if stage == "G14":
                nominal_seeds = {
                    case.random_seed for case in plan.cases if case.kind == "full_mission"
                }
                if len(nominal_seeds) < 2:
                    raise ValueError("G14 requires two distinct nominal full-mission seeds")
        return self

    def plan(self, stage: FlightStage) -> FlightStagePlan:
        return {"G12": self.g12, "G13": self.g13, "G14": self.g14}[stage]


class FlightStageResult(FrozenModel):
    stage: FlightStage
    case_id: str
    status: Literal["PASS", "ABORTED"]
    completed_phases: tuple[str, ...]
    writes: int
    abort_executed: bool
    authority_released: bool


SnapshotReader = Callable[[], Awaitable[AircraftStateSnapshot]]


class FlightStageExecutor:
    def __init__(
        self,
        config: FlightTestConfig,
        stage: FlightStage,
        authority: FlightControlAuthorityManager,
        gateway: ControlledFlightGateway,
        audit: JsonlFlightAudit,
        snapshot_reader: SnapshotReader,
    ) -> None:
        plan = config.plan(stage)
        if not plan.enabled or not config.approval.valid or not plan.approval.valid:
            raise ValueError(f"{stage} is not enabled with reviewed approval")
        if gateway.manager_id != authority.manager_id:
            raise ValueError("Flight gateway and authority capability roots differ")
        self.config = config
        self.stage = stage
        self.plan = plan
        self.authority = authority
        self.gateway = gateway
        self.audit = audit
        self.snapshot_reader = snapshot_reader

    async def run_case(
        self,
        case_id: str,
        authorization: FlightWriteAuthorization,
        scene: FlightSceneBaseline,
        *,
        fingerprint_matches: bool,
        telemetry_healthy: bool = True,
        conflict_detected: bool = False,
    ) -> FlightStageResult:
        case = next((item for item in self.plan.cases if item.case_id == case_id), None)
        if case is None:
            raise KeyError(f"Unknown {self.stage} case {case_id}")
        if authorization.aircraft_id != self.config.aircraft_id:
            raise PermissionError("Authorized aircraft does not match the flight configuration")
        if (
            scene.scenario_id != self.config.scene_id
            or scene.scenario_version != self.config.scene_version
        ):
            raise PermissionError("Loaded scene version does not match the flight configuration")
        if scene.checkpoint_id != case.checkpoint_id:
            raise PermissionError("Loaded checkpoint does not match the reviewed flight case")
        if scene.failure_profile_id != case.failure_profile_id:
            raise PermissionError("Loaded failure profile does not match the reviewed flight case")
        maximum_writes = sum(phase.maximum_steps for phase in case.phases) + len(
            case.abort_plan.controls
        )
        self.authority.request_lease(
            authorization,
            self.stage,
            ttl_s=self.config.lease_ttl_s,
            max_writes=maximum_writes,
        )
        completed: list[str] = []
        writes = 0
        try:
            for phase in case.phases:
                supervisor = FlightEnvelopeSupervisor(
                    phase.state_envelope,
                    self.config.output_envelope,
                    max_snapshot_age_s=self.config.max_snapshot_age_s,
                    max_sim_time_step_s=self.config.max_sim_time_step_s,
                )
                phase_complete = False
                for _ in range(phase.maximum_steps):
                    snapshot = await self.snapshot_reader()
                    output = phase.control.as_output(phase.phase_id)
                    intent = FlightControlIntent(
                        run_id=authorization.run_id,
                        stage=self.stage,
                        phase_id=phase.phase_id,
                        requested_output=output,
                        upstream_intent_id=str(uuid4()),
                        telemetry_id=str(uuid4()),
                        simulator_time_s=snapshot.simulator_time_s or 0.0,
                    )
                    decision = supervisor.review(
                        intent,
                        snapshot,
                        authorization,
                        scene,
                        fingerprint_matches=fingerprint_matches,
                        telemetry_healthy=telemetry_healthy,
                        conflict_detected=conflict_detected,
                    )
                    if not decision.allowed:
                        await self._abort(case, output, decision.reasons)
                        return FlightStageResult(
                            stage=self.stage,
                            case_id=case.case_id,
                            status="ABORTED",
                            completed_phases=tuple(completed),
                            writes=writes + len(case.abort_plan.controls),
                            abort_executed=True,
                            authority_released=True,
                        )
                    if phase.completion.evaluate(snapshot):
                        phase_complete = True
                        break
                    await self._write_and_verify(
                        intent,
                        output,
                        decision.reasons,
                        snapshot=snapshot,
                    )
                    writes += 1
                    await asyncio.sleep(phase.sample_period_s)
                if not phase_complete:
                    await self._abort(
                        case,
                        phase.control.as_output(phase.phase_id),
                        ("phase timeout",),
                    )
                    return FlightStageResult(
                        stage=self.stage,
                        case_id=case.case_id,
                        status="ABORTED",
                        completed_phases=tuple(completed),
                        writes=writes + len(case.abort_plan.controls),
                        abort_executed=True,
                        authority_released=True,
                    )
                completed.append(phase.phase_id)
            self.authority.release()
            return FlightStageResult(
                stage=self.stage,
                case_id=case.case_id,
                status="PASS",
                completed_phases=tuple(completed),
                writes=writes,
                abort_executed=False,
                authority_released=True,
            )
        except Exception as exc:
            if self.authority.state is FlightAuthorityState.ACTIVE:
                try:
                    await self._abort(case, case.phases[0].control.as_output("fault"), (str(exc),))
                except Exception:
                    self.authority.fault(f"flight abort failed after {type(exc).__name__}")
            raise

    async def _write_and_verify(
        self,
        intent: FlightControlIntent,
        output: ControlOutput,
        reasons: tuple[str, ...],
        *,
        aborting: bool = False,
        snapshot: AircraftStateSnapshot | None = None,
    ) -> None:
        permit = self.authority.issue_permit(output)
        await self.gateway.write_controls(permit, output)
        readback_rows = await self.gateway.read_datarefs(self.config.readback_datarefs)
        actual = tuple(self._single(row) for row in readback_rows)
        expected = control_values(output)
        expected = tuple(0.0 if math.isclose(value, -998.0) else value for value in expected)
        if len(actual) != 4 or any(
            abs(observed - target) > self.config.readback_tolerance
            for observed, target in zip(actual, expected, strict=True)
        ):
            raise RuntimeError("Independent flight-control readback did not match command")
        self.audit.append(
            FlightWriteAuditRecord(
                monotonic_s=time.monotonic(),
                run_id=intent.run_id,
                stage=intent.stage,
                phase_id=intent.phase_id,
                config_id=self.config.config_id,
                config_version=self.config.version,
                scene_digest=self.authority.active_scene_digest,
                snapshot_sequence=0 if snapshot is None else snapshot.sequence,
                simulator_time_s=None if snapshot is None else snapshot.simulator_time_s,
                authority_state=self.authority.state,
                requested_output=output,
                actual_readback=actual,
                safety_allowed=True,
                safety_reasons=reasons,
                sent=True,
                aborting=aborting,
                upstream_intent_id=intent.upstream_intent_id,
                telemetry_id=intent.telemetry_id,
            )
        )

    async def _abort(
        self, case: FlightCase, rejected_output: ControlOutput, reasons: tuple[str, ...]
    ) -> None:
        self.authority.begin_abort("; ".join(reasons))
        for index, control in enumerate(case.abort_plan.controls):
            output = control.as_output(f"{case.abort_plan.plan_id}.{index}")
            intent = FlightControlIntent(
                run_id=self.authority.active_run_id,
                stage=self.stage,
                phase_id=f"abort.{index}",
                requested_output=output,
                upstream_intent_id=str(uuid4()),
                telemetry_id=str(uuid4()),
                simulator_time_s=0.0,
            )
            await self._write_and_verify(intent, output, reasons, aborting=True)
        self.authority.release()
        del rejected_output

    @staticmethod
    def _single(values: tuple[float, ...]) -> float:
        if not values:
            raise RuntimeError("Flight-control readback was empty")
        value = float(values[0])
        if not math.isfinite(value):
            raise RuntimeError("Flight-control readback was non-finite")
        return value
