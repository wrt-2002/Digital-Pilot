from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import Field

from digital_pilot import behavior
from digital_pilot.control.mission import HessMissionController
from digital_pilot.flight_control import (
    PLANEPATH_OVERRIDE_DATAREF,
    ControlledFlightGateway,
    FlightAuthorityState,
    FlightControlAuthorityManager,
    FlightStage,
    planepath_override_values,
)
from digital_pilot.full_mission import (
    AbortMode,
    ClosedLoopMissionController,
    CognitiveMissionCoordinator,
    CognitiveMissionTrace,
    DiscreteFlightAction,
    FullMissionConfig,
    FullMissionResult,
    FullMissionStateMachine,
    MissionControlModel,
    MissionGuidance,
    MissionPhaseState,
    effective_airspeed_kt,
    mission_pitch_reference,
    wrapped_heading_error,
)
from digital_pilot.provenance import FlightSceneBaseline, FlightWriteAuthorization
from digital_pilot.types import AircraftStateSnapshot, ControlOutput, FrozenModel


def _remaining_cycle_sleep_s(period_s: float, *, started_s: float, now_s: float) -> float:
    """Sleep only for the unused part of a control period."""

    elapsed_s = max(0.0, now_s - started_s)
    return max(0.0, period_s - elapsed_s)


class MissionAuditRecord(FrozenModel):
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    wall_time: datetime = Field(default_factory=lambda: datetime.now(UTC))
    monotonic_s: float
    run_id: str
    stage: FlightStage
    event_type: Literal[
        "cognitive_cycle",
        "phase",
        "control_write",
        "brake_write",
        "discrete_write",
        "procedure_check",
        "deviation",
        "abort",
        "release",
        "renewal",
    ]
    phase: MissionPhaseState
    snapshot_sequence: int
    simulator_time_s: float | None
    upstream_event_id: str | None = None
    semantic_action: str | None = None
    dataref: str | None = None
    command: str | None = None
    target_values: tuple[float, ...] = ()
    actual_values: tuple[float, ...] = ()
    control: ControlOutput | None = None
    control_sample: MissionControlSample | None = None
    cognitive_trace: CognitiveMissionTrace | None = None
    authority_state: FlightAuthorityState
    reasons: tuple[str, ...] = ()


class MissionControlSample(FrozenModel):
    """Target, aircraft response and runway geometry for one control write."""

    source_rule_id: str
    waypoint_id: str | None = None
    target_heading_deg: float
    target_airspeed_kt: float
    target_altitude_ft: float | None = None
    target_pitch_deg: float
    target_roll_deg: float
    actual_heading_deg: float
    actual_airspeed_kt: float
    actual_altitude_ft: float
    actual_agl_ft: float
    actual_pitch_deg: float
    actual_roll_deg: float
    vertical_speed_fpm: float
    ground_speed_mps: float
    runway_along_m: float
    runway_cross_track_m: float
    on_ground: bool
    heading_error_deg: float
    airspeed_error_kt: float
    altitude_error_ft: float | None = None
    pitch_error_deg: float
    roll_error_deg: float


MissionAuditRecord.model_rebuild()


class JsonlMissionAudit:
    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, record: MissionAuditRecord) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(record.model_dump_json() + "\n")
            stream.flush()


class FullMissionExecutor:
    CONTROL_READBACKS = (
        "sim/joystick/yoke_pitch_ratio",
        "sim/joystick/yoke_roll_ratio",
        "sim/joystick/yoke_heading_ratio",
        "sim/cockpit2/engine/actuators/throttle_ratio",
    )

    def __init__(
        self,
        config: FullMissionConfig,
        stage: FlightStage,
        authority: FlightControlAuthorityManager,
        gateway: ControlledFlightGateway,
        snapshot_reader: Callable[[], Awaitable[AircraftStateSnapshot]],
        audit: JsonlMissionAudit,
        *,
        sample_hz: float = 10.0,
        controller: MissionControlModel | None = None,
        vision_observer: Callable[[AircraftStateSnapshot, MissionGuidance], None] | None = None,
    ) -> None:
        if not 2.0 <= sample_hz <= 20.0:
            raise ValueError("Full-mission sample rate must be within 2..20 Hz")
        if authority.manager_id != gateway.manager_id:
            raise ValueError("Mission gateway and authority capability roots differ")
        self.config = config
        self.stage = stage
        self.authority = authority
        self.gateway = gateway
        self.snapshot_reader = snapshot_reader
        self.audit = audit
        self.sample_period_s = 1.0 / sample_hz
        self.controller = controller or ClosedLoopMissionController(config)
        self.vision_observer = vision_observer
        lateral = (
            self.controller.roll_channel if isinstance(self.controller, HessMissionController)
            else None
        )
        self.machine = FullMissionStateMachine(config, passed_waypoint_capture=bool(
            lateral is not None and lateral.manifest.guidance.mode == "path_follow"
            and lateral.manifest.execution.composition != "shadow"
        ))
        self.cognition = CognitiveMissionCoordinator()
        self.control_writes = 0
        self.discrete_writes = 0
        self.completed: list[MissionPhaseState] = []
        self.deviations: list[str] = []
        self._last_control_readback: tuple[float, float, float] | None = None
        self._control_conflict_started_s: float | None = None
        self._run_id = ""

    async def run(
        self,
        authorization: FlightWriteAuthorization,
        scene: FlightSceneBaseline,
        *,
        fingerprint_matches: bool,
        prerequisite_g12_passed: bool = False,
        prerequisite_g13_passed: bool = False,
        telemetry_healthy: bool = True,
        conflict_detected: bool = False,
        continue_advisory_failures: bool = False,
        continue_through_landing: bool = False,
        landing_debug: bool = False,
        resume_phase: MissionPhaseState | None = None,
        maximum_steps: int = 100_000,
    ) -> FullMissionResult:
        self._preflight_gate(
            authorization,
            scene,
            fingerprint_matches=fingerprint_matches,
            prerequisite_g12_passed=prerequisite_g12_passed,
            prerequisite_g13_passed=prerequisite_g13_passed,
            telemetry_healthy=telemetry_healthy,
            conflict_detected=conflict_detected,
            landing_debug=landing_debug,
        )
        if landing_debug and (self.stage != "G13" or not continue_advisory_failures):
            raise PermissionError("Landing debug requires G13 discovery mode")
        self.machine.approach_deviations_are_advisory = continue_advisory_failures and (
            continue_through_landing or landing_debug
        )
        if resume_phase is not None:
            if self.stage != "G12" or resume_phase is not MissionPhaseState.BEFORE_TAKEOFF:
                raise PermissionError("Only the reviewed G12 after-start checkpoint may resume")
            self.machine.start_at(resume_phase)
            self.completed.extend(
                (
                    MissionPhaseState.COLD_DARK,
                    MissionPhaseState.PREFLIGHT,
                    MissionPhaseState.ENGINE_START,
                )
            )
        elif self.stage == "G13":
            if landing_debug:
                final_index = next(
                    index
                    for index, waypoint in enumerate(self.config.route.waypoints)
                    if waypoint.waypoint_id == self.config.landing_debug_checkpoint.waypoint_id
                )
                self.machine.start_at(MissionPhaseState.DESCENT, route_index=final_index)
            else:
                self.machine.start_at(
                    MissionPhaseState.APPROACH,
                    route_index=len(self.config.route.waypoints) - 1,
                )
        self._run_id = authorization.run_id
        self.authority.request_lease(
            authorization,
            self.stage,
            ttl_s=600.0,
            max_writes=self._maximum_writes(maximum_steps),
        )
        if landing_debug:
            # Scene setup intentionally leaves the aircraft frozen at the
            # reviewed return.final checkpoint.  Release it only after this
            # executor owns an active lease, so no uncontrolled simulation
            # interval exists between the setup and control processes.
            dataref = PLANEPATH_OVERRIDE_DATAREF
            values = planepath_override_values(False)
            permit = self.authority.issue_dataref_permit(dataref, values)
            with behavior.span("discrete", "landing_debug.unfreeze", origin="test_setup"):
                await self.gateway.write_dataref(permit, dataref, values)
            self.discrete_writes += 1
            # Allow one controlled physics frame to replace the frozen scene's
            # cached airspeed and wheel-load indications before the first
            # cognitive/control sample is evaluated.
            await asyncio.sleep(self.sample_period_s)
        previous_sim_time: float | None = None
        previous_phase = self.machine.phase
        phase_actions_verified = not self.config.actions_for(self.machine.phase)
        try:
            for _ in range(maximum_steps):
                cycle_started_s = time.monotonic()
                snapshot = await self._snapshot()
                self._verify_snapshot(snapshot, authorization)
                behavior.phase(self.machine.phase.value)
                sim_time = snapshot.simulator_time_s
                dt_s = self.sample_period_s
                if sim_time is not None and previous_sim_time is not None:
                    dt_s = sim_time - previous_sim_time
                    if not 0.0 < dt_s <= 1.0:
                        raise RuntimeError("Simulator time did not advance continuously")
                previous_sim_time = sim_time
                with behavior.span(
                    "cognition", "mission.guidance", source="mission_state_machine",
                    observed_sample_sequence=snapshot.sequence,
                ) as decision:
                    step = self.machine.step(
                        snapshot,
                        self.controller,
                        dt_s,
                        phase_actions_verified=phase_actions_verified,
                    )
                    behavior.annotation(
                        rule_id=step.guidance.source_rule_id, decision=step.guidance,
                        abort_mode=step.abort_mode, reasons=step.reasons,
                    )
                decision_id = decision.identifier if decision else None
                behavior.phase(step.phase.value)
                control_snapshot = snapshot
                if self.vision_observer is not None:
                    self.vision_observer(control_snapshot, step.guidance)
                controller_trace = (
                    self.controller.last_cognitive_trace
                    if isinstance(self.controller, HessMissionController)
                    else None
                )
                if step.reasons and step.abort_mode is AbortMode.NONE:
                    for reason in step.reasons:
                        if reason in self.deviations:
                            continue
                        self.deviations.append(reason)
                        self.audit.append(
                            MissionAuditRecord(
                                monotonic_s=time.monotonic(),
                                run_id=self._run_id,
                                stage=self.stage,
                                event_type="deviation",
                                phase=step.phase,
                                snapshot_sequence=snapshot.sequence,
                                simulator_time_s=snapshot.simulator_time_s,
                                authority_state=self.authority.state,
                                reasons=(reason,),
                            )
                        )
                if step.phase is not previous_phase:
                    self.completed.append(previous_phase)
                    previous_phase = step.phase
                    phase_actions_verified = not step.entry_actions
                    self._audit_event("phase", step.phase, snapshot, reasons=step.reasons)
                if step.entry_actions:
                    for action in step.entry_actions:
                        try:
                            snapshot = await self._execute_action(
                                action, snapshot, authorization, decision_id=decision_id
                            )
                        except Exception as exc:
                            if (
                                not continue_advisory_failures
                                or action.failure_severity != "advisory"
                            ):
                                raise
                            snapshot = await self._snapshot()
                            self._verify_snapshot(snapshot, authorization)
                            reason = f"{action.action_id}: {type(exc).__name__}: {exc}"
                            self.deviations.append(reason)
                            self.audit.append(
                                MissionAuditRecord(
                                    monotonic_s=time.monotonic(),
                                    run_id=self._run_id,
                                    stage=self.stage,
                                    event_type="deviation",
                                    phase=step.phase,
                                    snapshot_sequence=snapshot.sequence,
                                    simulator_time_s=snapshot.simulator_time_s,
                                    semantic_action=action.semantic_action,
                                    dataref=action.dataref,
                                    command=action.command,
                                    authority_state=self.authority.state,
                                    reasons=(reason,),
                                )
                            )
                        previous_sim_time = snapshot.simulator_time_s
                    phase_actions_verified = True
                if step.abort_mode not in {AbortMode.NONE, AbortMode.GO_AROUND}:
                    return await self._abort(snapshot, step.abort_mode, step.reasons)
                trace = controller_trace or self.cognition.evaluate(
                    control_snapshot, step.guidance
                )
                behavior.point(
                    "cognition", "mission.trace_applied", source="mission_snapshot",
                    trace_id=trace.trace_id, decision_id=decision_id,
                    rule_id=trace.production_rule_id,
                    observed_sample_sequence=trace.snapshot_sequence,
                )
                self.audit.append(
                    MissionAuditRecord(
                        monotonic_s=time.monotonic(),
                        run_id=self._run_id,
                        stage=self.stage,
                        event_type="cognitive_cycle",
                        phase=step.phase,
                        snapshot_sequence=control_snapshot.sequence,
                        simulator_time_s=control_snapshot.simulator_time_s,
                        cognitive_trace=trace,
                        authority_state=self.authority.state,
                    )
                )
                if self._stage_complete(
                    step.phase,
                    continue_through_landing=continue_through_landing,
                ):
                    if step.phase is not MissionPhaseState.COMPLETE:
                        try:
                            await self._pause_simulator(snapshot)
                        except Exception as exc:
                            if not continue_advisory_failures:
                                raise
                            reason = f"endpoint pause unavailable: {type(exc).__name__}: {exc}"
                            self.deviations.append(reason)
                            self.audit.append(
                                MissionAuditRecord(
                                    monotonic_s=time.monotonic(),
                                    run_id=self._run_id,
                                    stage=self.stage,
                                    event_type="deviation",
                                    phase=step.phase,
                                    snapshot_sequence=snapshot.sequence,
                                    simulator_time_s=snapshot.simulator_time_s,
                                    semantic_action="simulator.pause_for_safe_release",
                                    dataref="sim/time/paused",
                                    authority_state=self.authority.state,
                                    reasons=(reason,),
                                )
                            )
                    neutral = ControlOutput(
                        control_model_id="mission_stage_release",
                        pitch=0.0,
                        roll=0.0,
                        yaw=0.0,
                        throttle=0.0,
                        metadata={"completed_phase": step.phase.value},
                    )
                    await self._write_control(neutral, snapshot)
                    self.authority.release()
                    self._audit_event("release", step.phase, snapshot)
                    return FullMissionResult(
                        status=("COMPLETED_WITH_DEVIATIONS" if self.deviations else "PASS"),
                        final_phase=step.phase,
                        completed_phases=tuple(self.completed),
                        control_writes=self.control_writes,
                        discrete_writes=self.discrete_writes,
                        authority_released=True,
                        reasons=tuple(self.deviations),
                    )
                with behavior.span(
                    "continuous", "control_cycle", origin="digital_pilot", decision_id=decision_id,
                ):
                    await self._write_control(step.control, snapshot, step.guidance)
                    if step.phase in {
                        MissionPhaseState.TOUCHDOWN,
                        MissionPhaseState.ROLLOUT,
                    }:
                        brake_ratio = (
                            self.config.targets.touchdown_brake_ratio
                            if step.phase is MissionPhaseState.TOUCHDOWN
                            else self.config.targets.slow_rollout_brake_ratio
                        )
                        await self._write_brakes(brake_ratio, snapshot)
                if self.authority.lease_remaining_s < 60.0:
                    self.authority.renew_lease(
                        authorization,
                        self.stage,
                        ttl_s=600.0,
                        max_writes=self._maximum_writes(maximum_steps),
                    )
                    self._audit_event("renewal", step.phase, snapshot)
                await asyncio.sleep(
                    _remaining_cycle_sleep_s(
                        self.sample_period_s,
                        started_s=cycle_started_s,
                        now_s=time.monotonic(),
                    )
                )
            snapshot = await self._snapshot()
            return await self._abort(
                snapshot,
                AbortMode.NEUTRALIZE_AND_RELEASE,
                ("mission maximum step count exhausted",),
            )
        except asyncio.CancelledError:
            snapshot = await self._snapshot()
            return await self._abort(
                snapshot,
                AbortMode.NEUTRALIZE_AND_RELEASE,
                ("operator emergency stop",),
            )
        except Exception as exc:
            try:
                snapshot = await self._snapshot()
                return await self._abort(
                    snapshot,
                    AbortMode.NEUTRALIZE_AND_RELEASE,
                    (f"{type(exc).__name__}: {exc}",),
                )
            except Exception:
                self.authority.fault(f"mission abort failed after {type(exc).__name__}")
                raise

    def _preflight_gate(
        self,
        authorization: FlightWriteAuthorization,
        scene: FlightSceneBaseline,
        *,
        fingerprint_matches: bool,
        prerequisite_g12_passed: bool,
        prerequisite_g13_passed: bool,
        telemetry_healthy: bool,
        conflict_detected: bool,
        landing_debug: bool = False,
    ) -> None:
        reasons = []
        approved_controller = type(self.controller) is ClosedLoopMissionController or (
            type(self.controller) is HessMissionController
            and self.controller.live_write_ready
        )
        if not approved_controller:
            reasons.append(
                "injected mission controller is not approved for controlled flight writes "
                "or lacks calibration"
            )
        if not authorization.valid or self.stage not in authorization.allowed_stages:
            reasons.append("RUN_ID-bound flight authorization is invalid")
        if authorization.aircraft_id != self.config.aircraft_id:
            reasons.append("authorized aircraft differs from mission aircraft")
        if (
            not scene.all_confirmed
            or scene.immutable_digest != authorization.scene.immutable_digest
        ):
            reasons.append("flight scene is incomplete or changed")
        if (
            scene.airport_icao != self.config.airport_icao
            or scene.runway_id != self.config.runway.runway_id
        ):
            reasons.append("flight scene is not CYKF runway 08")
        if not fingerprint_matches:
            reasons.append("session fingerprint changed")
        if not telemetry_healthy:
            reasons.append("mission evidence telemetry is unavailable")
        if conflict_detected:
            reasons.append("mutual-control conflict detected")
        if (
            self.stage in {"G13", "G14"}
            and not prerequisite_g12_passed
            and not (self.stage == "G13" and landing_debug)
        ):
            reasons.append("G12 prerequisite is not PASS")
        if self.stage == "G14" and not prerequisite_g13_passed:
            reasons.append("G13 prerequisite is not PASS")
        if self.stage == "G14" and self.config.validation_status != "live_validated":
            reasons.append("G14 is disabled until staged live validation is recorded")
        if reasons:
            raise PermissionError("; ".join(reasons))

    async def _snapshot(self) -> AircraftStateSnapshot:
        snapshot = await self.snapshot_reader()
        if not isinstance(snapshot, AircraftStateSnapshot):
            raise TypeError("snapshot_reader returned an invalid value")
        behavior.frame(snapshot)
        return snapshot

    def _verify_snapshot(
        self, snapshot: AircraftStateSnapshot, authorization: FlightWriteAuthorization
    ) -> None:
        age_s = (datetime.now(UTC) - snapshot.timestamp).total_seconds()
        if age_s > self.config.maximum_snapshot_age_s:
            raise RuntimeError("mission snapshot is stale")
        if snapshot.aircraft_id != authorization.aircraft_id:
            raise RuntimeError("aircraft identity changed during mission")
        if snapshot.stale_signals:
            raise RuntimeError("mission snapshot contains stale signals")
        conflict_present = False
        for index, name in enumerate(("pilot_input.pitch", "pilot_input.roll", "pilot_input.yaw")):
            value = snapshot.signals.get(name)
            if not isinstance(value, int | float) or isinstance(value, bool):
                raise RuntimeError(f"physical control signal unavailable: {name}")
            observed = float(value)
            threshold = self.config.control_conflict_threshold
            matches_neutral_hardware = abs(observed) <= threshold
            matches_commanded_output = (
                self._last_control_readback is not None
                and abs(observed - self._last_control_readback[index]) <= threshold
            )
            if not matches_neutral_hardware and not matches_commanded_output:
                conflict_present = True
        if not conflict_present:
            self._control_conflict_started_s = None
            return
        observed_time_s = (
            snapshot.simulator_time_s if snapshot.simulator_time_s is not None else time.monotonic()
        )
        if self._control_conflict_started_s is None:
            self._control_conflict_started_s = observed_time_s
            return
        conflict_duration_s = observed_time_s - self._control_conflict_started_s
        if conflict_duration_s >= self.config.control_conflict_hold_s:
            raise RuntimeError("mutual-control conflict detected")

    async def _execute_repeated_dataref(
        self,
        action: DiscreteFlightAction,
        authorization: FlightWriteAuthorization | None,
    ) -> int:
        if (
            action.dataref is None
            or action.target_value is None
            or action.verification_value is None
        ):
            raise RuntimeError(f"Repeated DataRef contract is incomplete: {action.action_id}")
        packets_sent = 0
        transition_complete = action.hold_transition_dataref is None
        pulse_count = math.ceil(action.hold_seconds / action.command_repeat_interval_s)
        try:
            for pulse_index in range(pulse_count):
                elapsed_s = pulse_index * action.command_repeat_interval_s
                pulse_values = (action.target_value,)
                pulse = self.authority.issue_dataref_permit(action.dataref, pulse_values)
                await self.gateway.write_dataref(pulse, action.dataref, pulse_values)
                if pulse_index == 0:
                    behavior.point("detail", "hold_begin", timing_basis="gateway_return")
                packets_sent += 1
                self.discrete_writes += 1
                if not transition_complete and elapsed_s >= action.hold_transition_delay_s:
                    transition_target = action.hold_transition_target_value
                    transition_signal = action.hold_transition_verification_signal
                    transition_dataref = action.hold_transition_dataref
                    if (
                        transition_target is None
                        or transition_signal is None
                        or transition_dataref is None
                    ):
                        raise RuntimeError(f"Hold transition is incomplete: {action.action_id}")
                    values = (transition_target,)
                    permit = self.authority.issue_dataref_permit(transition_dataref, values)
                    await self.gateway.write_dataref(permit, transition_dataref, values)
                    packets_sent += 1
                    self.discrete_writes += 1
                    transition_readback = await self._snapshot()
                    if authorization is not None:
                        self._verify_snapshot(transition_readback, authorization)
                    observed = transition_readback.signals.get(transition_signal)
                    if not isinstance(observed, int | float | bool) or not math.isclose(
                        float(observed),
                        transition_target,
                        abs_tol=action.hold_transition_tolerance,
                    ):
                        raise RuntimeError(f"Hold transition readback mismatch: {action.action_id}")
                    transition_complete = True
                latest = await self._monitored_wait(
                    min(action.command_repeat_interval_s, action.hold_seconds - elapsed_s),
                    authorization,
                )
                if (
                    action.stop_when_outcome_reached
                    and transition_complete
                    and latest is not None
                    and action.outcome_signal is not None
                    and action.outcome_minimum is not None
                ):
                    outcome = latest.signals.get(action.outcome_signal)
                    if (
                        isinstance(outcome, int | float)
                        and not isinstance(outcome, bool)
                        and math.isfinite(float(outcome))
                        and float(outcome) >= action.outcome_minimum
                        and (
                            action.outcome_maximum is None
                            or float(outcome) <= action.outcome_maximum
                        )
                    ):
                        break
        finally:
            if self.authority.state is FlightAuthorityState.ACTIVE:
                release_values = (action.verification_value,)
                for _ in range(3):
                    release = self.authority.issue_dataref_permit(action.dataref, release_values)
                    await self.gateway.write_dataref(release, action.dataref, release_values)
                    behavior.point("detail", "hold_end", timing_basis="gateway_return")
                    packets_sent += 1
                    self.discrete_writes += 1
                    settled = await self._monitored_wait(0.05, authorization)
                    if settled is not None:
                        observed = settled.signals.get(action.verification_signal)
                        if isinstance(observed, int | float | bool) and math.isclose(
                            float(observed),
                            action.verification_value,
                            abs_tol=action.tolerance,
                        ):
                            break
        return packets_sent

    async def _execute_action(
        self,
        action: DiscreteFlightAction,
        snapshot: AircraftStateSnapshot,
        authorization: FlightWriteAuthorization | None = None,
        *,
        decision_id: int | None = None,
    ) -> AircraftStateSnapshot:
        with behavior.span(
            "discrete", action.semantic_action, action_id=action.action_id, origin="digital_pilot",
            target=action.target_value, kind=action.kind, dataref=action.dataref,
            command=action.command, rule_event_id=decision_id, planned_hold_s=action.hold_seconds,
        ):
            return await self._perform_action(action, snapshot, authorization)

    async def _perform_action(
        self,
        action: DiscreteFlightAction,
        snapshot: AircraftStateSnapshot,
        authorization: FlightWriteAuthorization | None,
    ) -> AircraftStateSnapshot:
        packets_sent = 0
        if (
            action.kind == "dataref_repeat"
            and action.dataref is not None
            and action.target_value is not None
        ):
            packets_sent += await self._execute_repeated_dataref(action, authorization)
        elif action.kind == "command_repeat" and action.command is not None:
            transition_complete = action.hold_transition_dataref is None
            pulse_count = math.ceil(action.hold_seconds / action.command_repeat_interval_s)
            for pulse_index in range(pulse_count):
                elapsed_s = pulse_index * action.command_repeat_interval_s
                command_pulse = self.authority.issue_command_permit(action.command, "once")
                await self.gateway.write_command(command_pulse, action.command, "once")
                if pulse_index == 0:
                    behavior.point("detail", "hold_begin", timing_basis="gateway_return")
                packets_sent += 1
                self.discrete_writes += 1
                if not transition_complete and elapsed_s >= action.hold_transition_delay_s:
                    transition_target = action.hold_transition_target_value
                    transition_signal = action.hold_transition_verification_signal
                    transition_dataref = action.hold_transition_dataref
                    if (
                        transition_target is None
                        or transition_signal is None
                        or transition_dataref is None
                    ):
                        raise RuntimeError(f"Hold transition is incomplete: {action.action_id}")
                    values = (transition_target,)
                    permit = self.authority.issue_dataref_permit(transition_dataref, values)
                    await self.gateway.write_dataref(permit, transition_dataref, values)
                    packets_sent += 1
                    self.discrete_writes += 1
                    transition_readback = await self._snapshot()
                    if authorization is not None:
                        self._verify_snapshot(transition_readback, authorization)
                    observed = transition_readback.signals.get(transition_signal)
                    if not isinstance(observed, int | float | bool) or not math.isclose(
                        float(observed),
                        transition_target,
                        abs_tol=action.hold_transition_tolerance,
                    ):
                        raise RuntimeError(f"Hold transition readback mismatch: {action.action_id}")
                    transition_complete = True
                await self._monitored_wait(
                    min(action.command_repeat_interval_s, action.hold_seconds - elapsed_s),
                    authorization,
                )
            behavior.point("detail", "hold_end", timing_basis="sequence_finished")
        elif action.kind == "command_hold" and action.command is not None:
            begin = self.authority.issue_command_permit(action.command, "begin")
            await self.gateway.write_command(begin, action.command, "begin")
            packets_sent += 1
            self.discrete_writes += 1
            try:
                if action.hold_transition_dataref is not None:
                    await self._monitored_wait(action.hold_transition_delay_s, authorization)
                    transition_target = action.hold_transition_target_value
                    transition_signal = action.hold_transition_verification_signal
                    if transition_target is None or transition_signal is None:
                        raise RuntimeError(f"Hold transition is incomplete: {action.action_id}")
                    values = (transition_target,)
                    permit = self.authority.issue_dataref_permit(
                        action.hold_transition_dataref, values
                    )
                    await self.gateway.write_dataref(permit, action.hold_transition_dataref, values)
                    packets_sent += 1
                    self.discrete_writes += 1
                    transition_readback = await self._snapshot()
                    if authorization is not None:
                        self._verify_snapshot(transition_readback, authorization)
                    observed = transition_readback.signals.get(transition_signal)
                    if not isinstance(observed, int | float | bool) or not math.isclose(
                        float(observed),
                        transition_target,
                        abs_tol=action.hold_transition_tolerance,
                    ):
                        raise RuntimeError(f"Hold transition readback mismatch: {action.action_id}")
                    await self._monitored_wait(
                        action.hold_seconds - action.hold_transition_delay_s,
                        authorization,
                    )
                else:
                    await self._monitored_wait(action.hold_seconds, authorization)
            finally:
                end = self.authority.issue_command_permit(action.command, "end")
                await self.gateway.write_command(end, action.command, "end")
                packets_sent += 1
                self.discrete_writes += 1
        elif action.kind == "set":
            if action.dataref is None or action.target_value is None:
                raise RuntimeError(f"Discrete action target is incomplete: {action.action_id}")
            values = (action.target_value,)
            permit = self.authority.issue_dataref_permit(action.dataref, values)
            await self.gateway.write_dataref(permit, action.dataref, values)
            packets_sent += 1
            self.discrete_writes += 1
            if action.hold_seconds:
                behavior.point("detail", "hold_begin", timing_basis="gateway_return")
                await self._monitored_wait(action.hold_seconds, authorization)
                behavior.point("detail", "hold_end", timing_basis="sequence_finished")
        elif action.kind == "verify" and action.hold_seconds:
            await self._monitored_wait(action.hold_seconds, authorization)
        readback = await self._snapshot()
        if authorization is not None:
            self._verify_snapshot(readback, authorization)
        actual = readback.signals.get(action.verification_signal)
        behavior.point(
            "detail", "readback", actual=actual, verification_signal=action.verification_signal,
        )
        behavior.annotation(sent=bool(packets_sent))
        if not isinstance(actual, int | float | bool):
            raise RuntimeError(f"Discrete action readback unavailable: {action.action_id}")
        actual_value = float(actual)
        expected_value = action.verification_value
        if expected_value is None and action.kind == "set":
            expected_value = action.target_value
        mismatch = expected_value is not None and not math.isclose(
            actual_value, expected_value, abs_tol=action.tolerance
        )
        mismatch = mismatch or (
            action.verification_minimum is not None and actual_value < action.verification_minimum
        )
        mismatch = mismatch or (
            action.verification_maximum is not None and actual_value > action.verification_maximum
        )
        if mismatch:
            raise RuntimeError(f"Discrete action readback mismatch: {action.action_id}")
        if action.outcome_signal is not None:
            outcome = readback.signals.get(action.outcome_signal)
            if not isinstance(outcome, int | float) or isinstance(outcome, bool):
                raise RuntimeError(f"Discrete action outcome unavailable: {action.action_id}")
            outcome_value = float(outcome)
            failed = not math.isfinite(outcome_value)
            failed = failed or (
                action.outcome_minimum is not None and outcome_value < action.outcome_minimum
            )
            failed = failed or (
                action.outcome_maximum is not None and outcome_value > action.outcome_maximum
            )
            if failed:
                raise RuntimeError(f"Discrete action outcome failed: {action.action_id}")
        targets = tuple(
            value
            for value in (
                expected_value,
                action.verification_minimum,
                action.verification_maximum,
            )
            if value is not None
        )
        self.audit.append(
            MissionAuditRecord(
                monotonic_s=time.monotonic(),
                run_id=self._run_id,
                stage=self.stage,
                event_type="discrete_write" if packets_sent else "procedure_check",
                phase=self.machine.phase,
                snapshot_sequence=readback.sequence,
                simulator_time_s=readback.simulator_time_s,
                semantic_action=action.semantic_action,
                dataref=action.dataref,
                command=action.command,
                target_values=targets,
                actual_values=(actual_value,),
                authority_state=self.authority.state,
            )
        )
        return readback

    async def _monitored_wait(
        self,
        duration_s: float,
        authorization: FlightWriteAuthorization | None,
    ) -> AircraftStateSnapshot | None:
        if duration_s <= 0.0:
            return None
        samples = max(1, math.ceil(duration_s / 0.1))
        period_s = duration_s / samples
        latest: AircraftStateSnapshot | None = None
        for _ in range(samples):
            await asyncio.sleep(period_s)
            latest = await self._snapshot()
            if authorization is not None:
                self._verify_snapshot(latest, authorization)
        return latest

    async def _write_control(
        self,
        output: ControlOutput,
        snapshot: AircraftStateSnapshot,
        guidance: MissionGuidance | None = None,
    ) -> None:
        scope = (
            nullcontext() if behavior.enclosing("continuous") else
            behavior.span("continuous", "control_release", origin="safety_cleanup")
        )
        with scope:
            behavior.annotation(
                pitch=output.pitch, roll=output.roll, yaw=output.yaw, throttle=output.throttle,
                aircraft_state=snapshot.signals, controller=output.control_model_id,
            )
            if guidance is not None:
                behavior.annotation(
                    target_pitch_deg=guidance.target_pitch_deg,
                    target_roll_deg=guidance.target_roll_deg,
                    target_heading_deg=guidance.target_heading_deg,
                    target_airspeed_kt=guidance.target_airspeed_kt,
                    target_altitude_ft=guidance.target_altitude_ft,
                    input_sample_sequence=snapshot.sequence,
                )
            await self._send_control(output, snapshot, guidance)

    async def _send_control(
        self,
        output: ControlOutput,
        snapshot: AircraftStateSnapshot,
        guidance: MissionGuidance | None,
    ) -> None:
        permit = self.authority.issue_permit(output)
        await self.gateway.write_controls(permit, output)
        behavior.annotation(gateway_write_returned=True)
        rows = await self.gateway.read_datarefs(self.CONTROL_READBACKS)
        if len(rows) != 4 or any(not row for row in rows):
            raise RuntimeError("Flight-control readback is incomplete")
        expected = (
            output.pitch,
            output.roll,
            output.yaw,
            0.0 if output.throttle is None else output.throttle,
        )
        actual = tuple(float(row[0]) for row in rows)
        behavior.point(
            "detail", "readback", readback_pitch=actual[0], readback_roll=actual[1],
            readback_yaw=actual[2], readback_throttle=actual[3],
        )
        if any(not math.isfinite(value) for value in actual):
            raise RuntimeError("Flight-control readback is non-finite")
        mismatched = any(
            abs(observed - target) > 0.05 for observed, target in zip(actual, expected, strict=True)
        )
        if mismatched:
            raise RuntimeError("Flight-control readback did not match command")
        self._last_control_readback = (actual[0], actual[1], actual[2])
        self.control_writes += 1
        self.audit.append(
            MissionAuditRecord(
                monotonic_s=time.monotonic(),
                run_id=self._run_id,
                stage=self.stage,
                event_type="control_write",
                phase=self.machine.phase,
                snapshot_sequence=snapshot.sequence,
                simulator_time_s=snapshot.simulator_time_s,
                target_values=expected,
                actual_values=actual,
                control=output,
                control_sample=(
                    self._control_sample(guidance, snapshot, output)
                    if guidance is not None
                    else None
                ),
                authority_state=self.authority.state,
            )
        )

    def _control_sample(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        output: ControlOutput,
    ) -> MissionControlSample:
        def number(name: str) -> float:
            value = snapshot.signals.get(name)
            if not isinstance(value, int | float) or isinstance(value, bool):
                raise RuntimeError(f"control metric signal unavailable: {name}")
            result = float(value)
            if not math.isfinite(result):
                raise RuntimeError(f"control metric signal is non-finite: {name}")
            return result

        actual_heading = number("navigation.heading_deg")
        actual_airspeed = effective_airspeed_kt(snapshot)
        actual_altitude = number("altitude.msl_ft")
        actual_pitch = number("attitude.pitch_deg")
        actual_roll = number("attitude.roll_deg")
        latitude = number("position.latitude_deg")
        longitude = number("position.longitude_deg")
        along, cross = self.config.runway.to_runway_frame(latitude, longitude)
        pitch_reference = mission_pitch_reference(self.config, guidance, snapshot)
        roll_reference = guidance.target_roll_deg
        lateral = output.metadata.get("hess_roll")
        if isinstance(lateral, dict) and lateral.get("active") is True and (
            lateral.get("composition") != "shadow"
        ):
            candidate_roll = lateral.get("reference_deg")
            if isinstance(candidate_roll, int | float) and not isinstance(candidate_roll, bool):
                if math.isfinite(candidate_roll):
                    roll_reference = float(candidate_roll)
        if output.control_model_id == "hess":
            candidate = output.metadata.get("filtered_pitch_reference_deg")
            if isinstance(candidate, int | float) and not isinstance(candidate, bool):
                numeric_candidate = float(candidate)
                if math.isfinite(numeric_candidate):
                    pitch_reference = numeric_candidate
        altitude_error = (
            None
            if guidance.target_altitude_ft is None
            else guidance.target_altitude_ft - actual_altitude
        )
        return MissionControlSample(
            source_rule_id=guidance.source_rule_id,
            waypoint_id=guidance.route_waypoint_id,
            target_heading_deg=guidance.target_heading_deg,
            target_airspeed_kt=guidance.target_airspeed_kt,
            target_altitude_ft=guidance.target_altitude_ft,
            target_pitch_deg=pitch_reference,
            target_roll_deg=roll_reference,
            actual_heading_deg=actual_heading,
            actual_airspeed_kt=actual_airspeed,
            actual_altitude_ft=actual_altitude,
            actual_agl_ft=number("altitude.agl_ft"),
            actual_pitch_deg=actual_pitch,
            actual_roll_deg=actual_roll,
            vertical_speed_fpm=number("vertical_speed.fpm"),
            ground_speed_mps=number("ground.speed_mps"),
            runway_along_m=along,
            runway_cross_track_m=cross,
            on_ground=bool(snapshot.signals.get("airframe.on_ground")),
            heading_error_deg=wrapped_heading_error(
                guidance.target_heading_deg, actual_heading
            ),
            airspeed_error_kt=guidance.target_airspeed_kt - actual_airspeed,
            altitude_error_ft=altitude_error,
            pitch_error_deg=pitch_reference - actual_pitch,
            roll_error_deg=roll_reference - actual_roll,
        )

    async def _write_brakes(self, ratio: float, snapshot: AircraftStateSnapshot) -> None:
        if not 0.0 <= ratio <= 1.0:
            raise ValueError("Wheel-brake ratio is outside 0..1")
        behavior.annotation(left_brake=ratio, right_brake=ratio)
        datarefs = (
            "sim/cockpit2/controls/left_brake_ratio",
            "sim/cockpit2/controls/right_brake_ratio",
        )
        for dataref in datarefs:
            permit = self.authority.issue_dataref_permit(dataref, (ratio,))
            await self.gateway.write_dataref(permit, dataref, (ratio,))
            self.discrete_writes += 1
        rows = await self.gateway.read_datarefs(datarefs)
        if len(rows) != 2 or any(not row for row in rows):
            raise RuntimeError("Wheel-brake readback is incomplete")
        actual = tuple(float(row[0]) for row in rows)
        behavior.point(
            "detail", "readback", readback_left_brake=actual[0], readback_right_brake=actual[1],
        )
        if any(not math.isfinite(value) or abs(value - ratio) > 0.03 for value in actual):
            raise RuntimeError("Wheel-brake readback did not match command")
        self.audit.append(
            MissionAuditRecord(
                monotonic_s=time.monotonic(),
                run_id=self._run_id,
                stage=self.stage,
                event_type="brake_write",
                phase=self.machine.phase,
                snapshot_sequence=snapshot.sequence,
                simulator_time_s=snapshot.simulator_time_s,
                target_values=(ratio, ratio),
                actual_values=actual,
                authority_state=self.authority.state,
            )
        )

    async def _pause_simulator(self, snapshot: AircraftStateSnapshot) -> None:
        with behavior.span(
            "discrete", "simulator.pause_for_safe_release", origin="safety_cleanup", target=True,
        ):
            await self._pause_and_verify(snapshot)

    async def _pause_and_verify(self, snapshot: AircraftStateSnapshot) -> None:
        dataref = "sim/time/paused"
        permit = self.authority.issue_dataref_permit(dataref, (1.0,))
        await self.gateway.write_dataref(permit, dataref, (1.0,))
        self.discrete_writes += 1
        readback = snapshot
        for _ in range(10):
            await asyncio.sleep(0.05)
            readback = await self._snapshot()
            if readback.signals.get("simulator.paused") is True:
                behavior.point("detail", "readback", actual=True)
                break
        else:
            raise RuntimeError("Staged-flight endpoint pause did not read back")
        self.audit.append(
            MissionAuditRecord(
                monotonic_s=time.monotonic(),
                run_id=self._run_id,
                stage=self.stage,
                event_type="discrete_write",
                phase=self.machine.phase,
                snapshot_sequence=snapshot.sequence,
                simulator_time_s=snapshot.simulator_time_s,
                semantic_action="simulator.pause_for_safe_release",
                dataref=dataref,
                target_values=(1.0,),
                actual_values=(1.0,),
                authority_state=self.authority.state,
            )
        )

    async def _abort(
        self,
        snapshot: AircraftStateSnapshot,
        mode: AbortMode,
        reasons: tuple[str, ...],
    ) -> FullMissionResult:
        behavior.point("cognition", "safety.abort", source="flight_safety",
                       decision=mode, reasons=reasons)
        try:
            self.controller.reset()
        except Exception as exc:
            reasons = (*reasons, f"controller reset failed: {exc}")
        if self.authority.state is FlightAuthorityState.ACTIVE:
            self.authority.begin_abort("; ".join(reasons) or mode.value)
        neutral = ControlOutput(
            control_model_id="mission_abort",
            pitch=0.0,
            roll=0.0,
            yaw=0.0,
            throttle=0.0,
            metadata={"abort_mode": mode.value},
        )
        if self.authority.state is FlightAuthorityState.ABORTING:
            on_ground = bool(snapshot.signals.get("airframe.on_ground"))
            paused = snapshot.signals.get("simulator.paused") is True
            cleanup_errors: list[str] = []
            try:
                if not on_ground and not paused:
                    try:
                        await self._pause_simulator(snapshot)
                        snapshot = await self._snapshot()
                    except Exception as exc:  # cleanup must continue after pause failure
                        cleanup_errors.append(f"pause cleanup failed: {exc}")
                try:
                    await self._write_control(neutral, snapshot)
                except Exception as exc:  # release remains mandatory
                    cleanup_errors.append(f"neutral cleanup failed: {exc}")
                if on_ground:
                    try:
                        with behavior.span(
                            "discrete", "parking_brake", origin="safety_cleanup", target=1.0,
                        ):
                            dataref = "sim/cockpit2/controls/parking_brake_ratio"
                            permit = self.authority.issue_dataref_permit(dataref, (1.0,))
                            await self.gateway.write_dataref(permit, dataref, (1.0,))
                            readback = await self._snapshot()
                            brake = readback.signals.get("controls.parking_brake_ratio")
                            behavior.point("detail", "readback", actual=brake)
                            if not isinstance(brake, int | float) or float(brake) < 0.95:
                                raise RuntimeError("Abort parking-brake readback failed")
                            self.discrete_writes += 1
                    except Exception as exc:
                        cleanup_errors.append(f"brake cleanup failed: {exc}")
                reasons = (*reasons, *cleanup_errors)
                self._audit_event("abort", MissionPhaseState.ABORTED, snapshot, reasons=reasons)
            finally:
                if self.authority.state is FlightAuthorityState.ABORTING:
                    self.authority.release()
                self._audit_event("release", MissionPhaseState.ABORTED, snapshot, reasons=reasons)
        return FullMissionResult(
            status="GO_AROUND" if mode is AbortMode.GO_AROUND else "ABORTED",
            final_phase=MissionPhaseState.ABORTED,
            completed_phases=tuple(self.completed),
            control_writes=self.control_writes,
            discrete_writes=self.discrete_writes,
            authority_released=self.authority.state is FlightAuthorityState.RELEASED,
            reasons=reasons,
        )

    def _stage_complete(
        self,
        phase: MissionPhaseState,
        *,
        continue_through_landing: bool = False,
    ) -> bool:
        if self.stage == "G12":
            if continue_through_landing:
                return phase is MissionPhaseState.COMPLETE
            return phase is MissionPhaseState.RETURN
        if self.stage == "G13":
            if self.machine.go_around_count:
                return phase is MissionPhaseState.RETURN
            return phase is MissionPhaseState.COMPLETE
        return phase is MissionPhaseState.COMPLETE

    def _maximum_writes(self, maximum_steps: int) -> int:
        action_packets = 0
        for plan in self.config.phase_actions:
            for action in plan.actions:
                if action.kind == "set":
                    action_packets += 1
                elif action.kind == "dataref_repeat":
                    action_packets += 3 + math.ceil(
                        action.hold_seconds / action.command_repeat_interval_s
                    )
                    if action.hold_transition_dataref is not None:
                        action_packets += 1
                elif action.kind == "command_hold":
                    action_packets += 2
                    if action.hold_transition_dataref is not None:
                        action_packets += 1
                elif action.kind == "command_repeat":
                    action_packets += math.ceil(
                        action.hold_seconds / action.command_repeat_interval_s
                    )
                    if action.hold_transition_dataref is not None:
                        action_packets += 1
        continuous_packets = maximum_steps * 3
        return min(100_000, continuous_packets + action_packets + 20)

    def _audit_event(
        self,
        event_type: Literal[
            "cognitive_cycle",
            "phase",
            "control_write",
            "discrete_write",
            "abort",
            "release",
            "renewal",
        ],
        phase: MissionPhaseState,
        snapshot: AircraftStateSnapshot,
        *,
        reasons: tuple[str, ...] = (),
    ) -> None:
        self.audit.append(
            MissionAuditRecord(
                monotonic_s=time.monotonic(),
                run_id=self._run_id,
                stage=self.stage,
                event_type=event_type,
                phase=phase,
                snapshot_sequence=snapshot.sequence,
                simulator_time_s=snapshot.simulator_time_s,
                authority_state=self.authority.state,
                reasons=reasons,
            )
        )
