from __future__ import annotations

import asyncio
import hashlib
import json
import math
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from typing import Any

from digital_pilot import __version__, behavior
from digital_pilot.assessment.diagnostics import SkillDiagnosticEngine
from digital_pilot.assessment.workload import QueueingNetworkWorkloadEstimator, WorkloadReport
from digital_pilot.cognition.actions import (
    BuildImaginalRepresentationAction,
    ManualActionRequest,
    RequestVisualAttentionAction,
    UpdateGoalAction,
)
from digital_pilot.cognition.loops import DynamicControlCognitiveLoop
from digital_pilot.cognition.production import (
    ProductionModule,
    RuleSetQuery,
    YamlProductionRuleRepository,
)
from digital_pilot.cognition.situation import SituationAwarenessModel
from digital_pilot.config.loader import ProjectConfig
from digital_pilot.control.factory import ControlSelection, build_control_model
from digital_pilot.control.guidance import CognitiveTargetHold
from digital_pilot.control.hess_config import HessModelManifest, HessPitchMapping
from digital_pilot.control.models import CascadedPidControlModel, ControlModel
from digital_pilot.mission.sop import ChecklistCognitivePhase, SopEngine
from digital_pilot.motor.module import (
    ContinuousActionExecutor,
    ContinuousActionPlan,
    DiscreteActionExecutor,
    DiscreteActionRequest,
    MotorModule,
    MotorTimingModel,
)
from digital_pilot.perception.modules import (
    AttentionController,
    AudioModule,
    ExternalVisualScanStrategy,
    PerceptualSceneBuilder,
    PerceptualSubnetwork,
    VisionModule,
)
from digital_pilot.perception.shadow_vision import ShadowVisualAttention, ShadowVisualDelivery
from digital_pilot.perception.timed_vision import (
    TimedVisionModule,
    VisionTimingConfig,
    VisionTimingMode,
)
from digital_pilot.registry.manifest import ModelRunManifest
from digital_pilot.registry.repositories import (
    AircraftRegistry,
    MissionRepository,
    PilotProfileRepository,
    SopRepository,
)
from digital_pilot.safety import (
    AircraftStateContinuityMonitor,
    Compatibility,
    ControlAuthorityManager,
    ControlConflictDetector,
    SafetySupervisor,
)
from digital_pilot.settings import get_settings
from digital_pilot.simulator.adapter import AircraftAdapter
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway
from digital_pilot.telemetry import (
    CompositeTelemetry,
    InMemoryTelemetry,
    JsonlTelemetry,
    TelemetryEvent,
)
from digital_pilot.types import AircraftStateSnapshot, ControlOutput, RunMode


class DigitalPilotRuntime:
    def __init__(
        self,
        project_root: Path,
        output_root: Path,
        state_source: str = "fixture",
        xpc_host: str | None = None,
        xpc_port: int | None = None,
        pilot_profile_id: str = "reference_standard_pilot",
        pilot_profile_version: str = "1.0.0",
        random_seed: int | None = None,
        duration_s: float | None = None,
        sample_hz: float = 10.0,
        control_model_id: str = "cascaded_pid",
        control_model_version: str | None = None,
        hess_pitch_gain_ratio_per_n: float | None = None,
        hess_pitch_sign: float | None = None,
        *,
        vision_timing: VisionTimingMode = "legacy",
        vision_initial_fixation: str | None = None,
        record_behavior: bool = True,
    ) -> None:
        self.project_root = project_root
        self.output_root = output_root
        self.state_source = state_source
        settings = get_settings(project_root)
        self.xpc_host = xpc_host or settings.xpc_host
        self.xpc_port = settings.xpc_port if xpc_port is None else xpc_port
        self.pilot_profile_id = pilot_profile_id
        self.pilot_profile_version = pilot_profile_version
        self.random_seed = random_seed
        self.duration_s = (
            10.0 if duration_s is None and state_source == "xpc" else duration_s or 0.0
        )
        self.sample_hz = sample_hz
        self.control_model_id = control_model_id
        if control_model_version is None and control_model_id in {"hess", "shadow_compare"}:
            control_model_version = HessModelManifest.load(
                project_root / "configs" / "control_models" / "hess" / "manifest.yaml"
            ).version
        self.control_model_version = control_model_version or "1.0.0"
        self.hess_pitch_gain_ratio_per_n = hess_pitch_gain_ratio_per_n
        self.hess_pitch_sign = hess_pitch_sign
        self.vision_timing = vision_timing
        self.vision_initial_fixation = vision_initial_fixation
        self.record_behavior = record_behavior
        self.motor: MotorModule | None = None

    async def run(self) -> tuple[ModelRunManifest, WorkloadReport, Path]:
        with ExitStack() as stack:
            return await self._run(stack)

    async def _run(self, stack: ExitStack) -> tuple[ModelRunManifest, WorkloadReport, Path]:
        config = ProjectConfig(
            root=self.project_root,
            pilot_profile_id=self.pilot_profile_id,
            pilot_profile_version=self.pilot_profile_version,
            random_seed=self.random_seed,
            duration_s=self.duration_s,
            sample_hz=self.sample_hz,
            control_model_id=self.control_model_id,
            control_model_version=self.control_model_version,
        )
        aircraft_root = self.project_root / "configs" / "aircraft" / config.aircraft_id
        aircraft = AircraftRegistry().load(aircraft_root)
        timed_vision = None
        vision_config_material = ""
        if self.vision_timing != "legacy":
            if not math.isfinite(self.sample_hz) or self.sample_hz <= 0.0:
                raise ValueError("Timed shadow vision requires a positive, finite sample rate")
            vision_config = VisionTimingConfig.load(aircraft_root / "vision_timing.yaml")
            timed_vision = TimedVisionModule(
                vision_config, self.vision_timing, self.vision_initial_fixation
            )
            vision_config_material = (
                f":{timed_vision.mode}:{timed_vision.fixation}:{vision_config.model_dump_json()}"
            )
        sop = SopRepository().load(
            self.project_root / "configs" / "sops" / config.sop_id / f"{config.sop_version}.yaml"
        )
        mission = MissionRepository().load(
            self.project_root
            / "configs"
            / "missions"
            / config.mission_id
            / f"{config.mission_version}.yaml"
        )
        profile = PilotProfileRepository().load(
            self.project_root
            / "configs"
            / "pilot_profiles"
            / config.pilot_profile_id
            / f"{config.pilot_profile_version}.yaml"
        )
        effective_seed = (
            config.random_seed if config.random_seed is not None else profile.random_seed
        )
        base_gains = aircraft.control_parameters["models"]["cascaded_pid"]
        legacy_parameters = {
            "pitch_kp": float(base_gains["pitch_kp"])
            * profile.control_gain_profile.get("pitch", 1.0),
            "roll_kp": float(base_gains["roll_kp"])
            * profile.control_gain_profile.get("roll", 1.0),
            "heading_kp": float(base_gains["heading_kp"])
            * profile.control_gain_profile.get("yaw", 1.0),
        }
        legacy_control = CascadedPidControlModel(legacy_parameters)
        control, control_model_config_hash = self._build_control_model(
            config.control_model_id,
            legacy_control,
            profile.pilot_profile_id,
            profile.version,
            profile.skill_level,
        )
        if config.control_model_version != control.version:
            raise ValueError(
                "Requested control model version "
                f"{config.control_model_version} does not match resolved version {control.version}"
            )
        rule_repository = YamlProductionRuleRepository(
            self.project_root / "configs" / "production_rules"
        )
        query = RuleSetQuery(
            aircraft_id=aircraft.package_id,
            tasks=("preflight", "takeoff"),
            strategy=profile.attention_strategy,
            competency_variants=profile.competency_variants,
        )
        rule_set = await rule_repository.get_rule_set(query)
        validation = await rule_repository.validate(rule_set)
        if not validation.valid:
            raise ValueError(f"Invalid production rule set: {validation.errors}")
        mode = RunMode.OFFLINE if self.state_source == "fixture" else RunMode.SHADOW
        manifest = ModelRunManifest(
            aircraft_package_id=aircraft.package_id,
            aircraft_package_version=aircraft.version,
            sop_package_id=sop.sop_package_id,
            sop_package_version=sop.version,
            production_rule_set_id=rule_set.rule_set_id,
            production_rule_set_version=rule_set.version,
            production_rule_set_hash=rule_set.content_hash,
            control_model_id=control.control_model_id,
            control_model_version=control.version,
            control_model_config_hash=control_model_config_hash,
            pilot_profile_id=profile.pilot_profile_id,
            pilot_profile_version=profile.version,
            mission_id=mission.mission_id,
            safety_profile_id=config.safety_profile_id,
            software_version=__version__,
            random_seed=effective_seed,
            configuration_hash=hashlib.sha256(
                (
                    f"{config.configuration_hash}:{aircraft.content_hash}:"
                    f"{control_model_config_hash}{vision_config_material}"
                ).encode()
            ).hexdigest(),
            run_mode=mode,
            state_source=self.state_source,
            duration_s=self.duration_s,
            sample_hz=self.sample_hz,
        )
        run_dir = self.output_root / manifest.run_id
        run_dir.mkdir(parents=True, exist_ok=False)
        manifest_path = run_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest.model_dump(mode="json"), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        stack.enter_context(
            behavior.capture(
                run_dir, manifest.run_id, "run-shadow", enabled=self.record_behavior,
                manifest=manifest, sample_hz=self.sample_hz, vision_timing=self.vision_timing,
            )
        )
        memory = InMemoryTelemetry()
        telemetry = CompositeTelemetry(memory, JsonlTelemetry(run_dir / "telemetry.jsonl"))
        telemetry.emit(
            TelemetryEvent(
                run_id=manifest.run_id,
                event_type="run.manifest",
                module="runtime",
                payload=manifest.model_dump(mode="json"),
            )
        )
        gateway = (
            ReadOnlyXpcGateway(self.xpc_host, self.xpc_port) if self.state_source == "xpc" else None
        )
        adapter = AircraftAdapter(aircraft, gateway)
        monitor = AircraftStateContinuityMonitor()
        conflict_detector = ControlConflictDetector()
        authority = ControlAuthorityManager()
        snapshot = await self._snapshot(adapter)
        monitor.observe(snapshot)

        def record_snapshot(observed_snapshot: AircraftStateSnapshot) -> None:
            behavior.frame(observed_snapshot)
            conflict = conflict_detector.observe(
                bool(
                    observed_snapshot.signals.get(
                        "automation.autopilot_engaged", False
                    )
                ),
                (
                    self._scalar_signal(observed_snapshot, "pilot_input.pitch"),
                    self._scalar_signal(observed_snapshot, "pilot_input.roll"),
                    self._scalar_signal(observed_snapshot, "pilot_input.yaw"),
                ),
                observed_snapshot.timestamp,
            )
            if conflict:
                authority.revoke("autopilot/manual-input conflict")
            telemetry.emit(
                TelemetryEvent(
                    run_id=manifest.run_id,
                    event_type="simulator.read_snapshot",
                    module="simulator",
                    payload={
                        "sequence": observed_snapshot.sequence,
                        "request_sequence": observed_snapshot.request_sequence,
                        "simulator_time_s": observed_snapshot.simulator_time_s,
                        "source": observed_snapshot.source,
                        "signals": observed_snapshot.signals,
                        "control_conflict": conflict,
                        "write_capability": False,
                    },
                )
            )

        record_snapshot(snapshot)
        behavior.phase("PREFLIGHT")
        perception = PerceptualSubnetwork(
            VisionModule(),
            AudioModule(),
            AttentionController(ExternalVisualScanStrategy()),
            telemetry,
            manifest.run_id,
            encoding_duration_ms=85.0 / profile.visual_encoding_speed,
        )
        scene_builder = PerceptualSceneBuilder(aircraft.perceptual_objects)
        timed_attention = None
        if timed_vision is not None:
            read_visual_snapshot = (
                partial(self._snapshot, AircraftAdapter(aircraft, gateway))
                if gateway is not None
                else None
            )
            timed_attention = ShadowVisualAttention(
                timed_vision,
                scene_builder,
                telemetry,
                manifest.run_id,
                1.0 / self.sample_hz,
                read_visual_snapshot,
            )
        production = ProductionModule(
            rule_set,
            telemetry,
            manifest.run_id,
            effective_seed,
            execution_time_s=profile.production_execution_time / profile.memory_retrieval_speed,
            stochastic_variation=profile.stochastic_variation,
        )
        motor = MotorModule(
            MotorTimingModel(
                preparation_ms=profile.motor_preparation_time * 1000.0,
                initiation_ms=profile.motor_initiation_time * 1000.0,
            ),
            DiscreteActionExecutor(),
            ContinuousActionExecutor(),
            telemetry,
            manifest.run_id,
        )
        self.motor = motor
        sop_engine = SopEngine(sop)
        attended: set[str] = set()
        working_memory: dict[str, Any] = {}
        visual_request_id: int | None = None
        visual_delivery: ShadowVisualDelivery | None = None
        while not sop_engine.complete:
            step = sop_engine.current_step
            phase = sop_engine.current_phase
            behavior.subtask(step.step_id)
            behavior.point(
                "cognition", "checklist.state", source="shadow_production",
                step_id=step.step_id, cognitive_phase=phase.value,
            )
            visual_check = (
                timed_attention if step.step_id == "preflight.oil_pressure_check" else None
            )
            scene = scene_builder.build(snapshot, step.checklist_text)
            context = {
                "goal": {
                    "phase": phase.value,
                    "step_id": step.step_id,
                },
                "current_sop_step": step.model_dump(mode="python"),
            }
            rule, actions = production.cycle(context)
            if rule is None:
                raise RuntimeError(
                    f"No production matched {step.step_id}/{phase.value}"
                )
            for action in actions:
                if isinstance(action, RequestVisualAttentionAction):
                    target = self._resolve_attention_target(action.parameters, step)
                    if visual_check is not None and target == step.target_component:
                        if phase == ChecklistCognitivePhase.ATTEND_AIRCRAFT_COMPONENT:
                            visual_request_id = await visual_check.start(target, snapshot)
                        else:
                            assert visual_request_id is not None
                            visual_delivery = await visual_check.wait_for_result(visual_request_id)
                            if (observed := visual_delivery.observation.object) is not None:
                                attended.add(target)
                                working_memory["last_visual"] = observed.value
                        continue
                    with behavior.span(
                        "cognition", "visual_observation", source="shadow_legacy",
                        object_id=target, observed_sample_sequence=scene.snapshot_sequence,
                        nominal_duration_ms=perception.encoding_duration_ms,
                    ):
                        encoded = perception.attend(scene, target)
                        behavior.annotation(
                            evidence={target: encoded.value} if encoded else None,
                            status_detail="observed" if encoded else "target_unavailable",
                        )
                    attended.add(target)
                    if encoded is not None:
                        working_memory["last_visual"] = encoded.value
                elif isinstance(action, BuildImaginalRepresentationAction):
                    imaginal: dict[str, Any] = {
                        "step_id": step.step_id,
                        "expected": step.expected_state,
                    }
                    causes: tuple[str, ...] = ()
                    if (
                        visual_check is not None
                        and phase == ChecklistCognitivePhase.FORM_STATUS_REPRESENTATION
                    ):
                        assert visual_delivery is not None
                        observation = visual_delivery.observation
                        assert observation.request_id == visual_request_id
                        imaginal.update(
                            {
                                "perceived": (
                                    observation.object.value
                                    if observation.object is not None
                                    else None
                                ),
                                "visual_request_id": observation.request_id,
                                "visual_sample_sequence": observation.sample_sequence,
                                "visual_received_at_ms": visual_delivery.received_at_ms,
                                "visual_failure": observation.failure,
                            }
                        )
                        causes = (visual_delivery.event_id,)
                    else:
                        imaginal["perceived"] = snapshot.signals.get(step.verification)
                    working_memory["imaginal"] = imaginal
                    behavior.point(
                        "cognition", "buffer.imaginal_change", source="shadow_production",
                        rule_id=rule.rule_id, evidence={step.verification: imaginal["perceived"]},
                        request_id=imaginal.get("visual_request_id"),
                        observed_sample_sequence=imaginal.get(
                            "visual_sample_sequence", snapshot.sequence
                        ),
                        state=imaginal,
                    )
                    telemetry.emit(
                        TelemetryEvent(
                            run_id=manifest.run_id,
                            event_type="buffer.imaginal_change",
                            module="imaginal",
                            payload=working_memory["imaginal"],
                            causes=causes,
                        )
                    )
                elif isinstance(action, UpdateGoalAction):
                    behavior.point(
                        "cognition", "buffer.goal_change", source="shadow_production",
                        rule_id=rule.rule_id, decision=action.parameters,
                    )
                    telemetry.emit(
                        TelemetryEvent(
                            run_id=manifest.run_id,
                            event_type="buffer.goal_change",
                            module="cognition",
                            payload=action.parameters,
                        )
                    )
                elif isinstance(action, ManualActionRequest):
                    self._handle_manual_request(step, snapshot, motor, telemetry, manifest.run_id)
            sop_engine.advance_phase()
        behavior.phase("TAKEOFF_SHADOW")
        takeoff_profile = {
            "engineering_targets": {
                "heading_deg": self._scalar_signal(snapshot, "navigation.heading_deg"),
                "airspeed_kt": 70.0,
                "pitch_deg": 7.0,
                "roll_deg": 0.0,
            }
        }
        loop = DynamicControlCognitiveLoop(telemetry, manifest.run_id, takeoff_profile)
        target_hold = CognitiveTargetHold()
        last_cognitive_update_s: float | None = None
        guidance_event_id: int | None = None
        cognitive_update_period_s = max(0.5, 1.0 / self.sample_hz)
        control_output: ControlOutput | None = None
        online_control = self.state_source == "xpc" and self.duration_s > 0.0
        control_sample_count = (
            max(1, round(self.duration_s * self.sample_hz)) if online_control else 1
        )
        for sample_index in range(control_sample_count):
            if online_control:
                if sample_index:
                    await asyncio.sleep(1.0 / self.sample_hz)
                control_snapshot = await self._snapshot(adapter)
                monitor.observe(control_snapshot)
                record_snapshot(control_snapshot)
            else:
                control_snapshot = snapshot
            current_time_s = (
                control_snapshot.simulator_time_s
                if control_snapshot.simulator_time_s is not None
                else control_snapshot.timestamp.timestamp()
            )
            new_guidance = None
            if (
                last_cognitive_update_s is None
                or current_time_s - last_cognitive_update_s >= cognitive_update_period_s
            ):
                with behavior.span(
                    "cognition", "guidance.decision", source="shadow_dynamic_control",
                    observed_sample_sequence=control_snapshot.sequence,
                ) as guidance_event:
                    new_guidance = loop.step(control_snapshot)
                    behavior.annotation(rule_id=new_guidance.source_rule_id, decision=new_guidance)
                guidance_event_id = guidance_event.identifier if guidance_event else None
                last_cognitive_update_s = current_time_s
                telemetry.emit(
                    TelemetryEvent(
                        run_id=manifest.run_id,
                        event_type="guidance.command",
                        module="guidance",
                        payload=new_guidance.model_dump(mode="json"),
                    )
                )
            held_guidance = target_hold.step(
                control_snapshot,
                new_guidance,
                current_phase="TAKEOFF",
            )
            with behavior.span(
                "continuous", "control_cycle", origin="shadow", sent=False,
                decision_id=guidance_event_id, guidance=held_guidance,
            ):
                control_output = control.compute(
                    held_guidance,
                    control_snapshot,
                    1.0 / self.sample_hz,
                )
                behavior.annotation(
                    pitch=control_output.pitch, roll=control_output.roll, yaw=control_output.yaw,
                    throttle=control_output.throttle, aircraft_state=control_snapshot.signals,
                )
            self._emit_control_telemetry(telemetry, manifest.run_id, control_output)
            snapshot = control_snapshot
        assert control_output is not None
        for semantic_control, value, verification in (
            ("flight.pitch", control_output.pitch, "attitude.pitch_deg"),
            ("flight.roll", control_output.roll, "attitude.roll_deg"),
            ("flight.yaw", control_output.yaw, "navigation.heading_deg"),
        ):
            motor.execute_continuous(
                ContinuousActionPlan(
                    semantic_control=semantic_control,
                    start_value=0.0,
                    target_value=value * profile.motor_execution_accuracy,
                    duration=0.3,
                    microstep_interval=0.1,
                    completion_tolerance=0.01,
                    abort_conditions=("warning.active", "snapshot.stale"),
                    verification_signal=verification,
                )
            )
        behavior.phase("ASSESSMENT")
        compatibility = Compatibility(
            aircraft_ok=aircraft.package_id in sop.compatible_aircraft,
            sop_ok=sop.task in mission.phases,
            rule_set_ok=validation.valid,
            control_model_ok=control.validation_status == "shadow_only",
        )
        authority_allowed = authority.authorize(mode, compatibility)
        reviewed_compatibility = (
            compatibility
            if authority_allowed
            else compatibility.model_copy(update={"control_model_ok": False})
        )
        with behavior.span("cognition", "safety.decision", source="shadow_safety"):
            decision = SafetySupervisor().review(control_output, mode, reviewed_compatibility)
            behavior.annotation(decision=decision, authority_state=authority.state)
        telemetry.emit(
            TelemetryEvent(
                run_id=manifest.run_id,
                event_type="safety.decision",
                module="safety_supervisor",
                payload={
                    **decision.model_dump(mode="json"),
                    "authority_state": authority.state.value,
                    "authority_reason": authority.reason,
                    "simulator_write_attempted": False,
                },
            )
        )
        with behavior.span(
            "cognition", "situation_awareness", source="shadow_assessment",
            observed_sample_sequence=scene.snapshot_sequence,
        ):
            sa = SituationAwarenessModel().assess(scene, attended, working_memory)
            behavior.annotation(state=sa, attended_objects=sorted(attended))
        telemetry.emit(
            TelemetryEvent(
                run_id=manifest.run_id,
                event_type="assessment.situation_awareness",
                module="situation_awareness",
                payload=sa.model_dump(mode="json"),
            )
        )
        workload = QueueingNetworkWorkloadEstimator(profile.workload_sensitivity).estimate(
            memory.events
        )
        telemetry.emit(
            TelemetryEvent(
                run_id=manifest.run_id,
                event_type="assessment.workload",
                module="workload",
                payload=workload.model_dump(mode="json"),
            )
        )
        diagnostic = SkillDiagnosticEngine().diagnose(
            "shadow run completed; no simulator write or observed human deviation",
            ("situation_awareness", "procedural_sequence"),
            memory.events,
        )
        telemetry.emit(
            TelemetryEvent(
                run_id=manifest.run_id,
                event_type="assessment.skill_diagnostic",
                module="skill_diagnostic",
                payload=diagnostic.model_dump(mode="json"),
            )
        )
        behavior.end_phase()
        summary_path = run_dir / "summary.json"
        summary_path.write_text(
            json.dumps(
                {
                    "manifest": manifest.model_dump(mode="json"),
                    "workload": workload.model_dump(mode="json"),
                    "situation_awareness": sa.model_dump(mode="json"),
                    "skill_diagnostic": diagnostic.model_dump(mode="json"),
                    "event_count": len(memory.events),
                    "simulator_writes": 0,
                    "controller": config.control_model_id,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        behavior.annotation(run_status="PASS")
        return manifest, workload, summary_path

    @staticmethod
    def _emit_control_telemetry(
        telemetry: CompositeTelemetry,
        run_id: str,
        control_output: ControlOutput,
    ) -> None:
        if control_output.control_model_id == "hess":
            telemetry.emit(
                TelemetryEvent(
                    run_id=run_id,
                    event_type="control.hess",
                    module="hess_control_model",
                    payload=control_output.metadata,
                )
            )
        elif control_output.control_model_id == "shadow_compare":
            telemetry.emit(
                TelemetryEvent(
                    run_id=run_id,
                    event_type="control.shadow_compare",
                    module="control_model",
                    payload=control_output.metadata,
                )
            )
            hess_output = control_output.metadata.get("hess_output")
            if isinstance(hess_output, dict):
                hess_metadata = hess_output.get("metadata")
                if isinstance(hess_metadata, dict):
                    telemetry.emit(
                        TelemetryEvent(
                            run_id=run_id,
                            event_type="control.hess",
                            module="hess_control_model",
                            payload=hess_metadata,
                        )
                    )
        telemetry.emit(
            TelemetryEvent(
                run_id=run_id,
                event_type="control.output",
                module="control_model",
                payload=control_output.model_dump(mode="json"),
            )
        )

    def _build_control_model(
        self,
        model_id: str,
        legacy: ControlModel,
        profile_id: str,
        profile_version: str,
        skill_level: str,
    ) -> tuple[ControlModel, str]:
        if model_id in {"legacy", "cascaded_pid"}:
            material = json.dumps(
                getattr(legacy, "parameters", {}), sort_keys=True
            ).encode()
            return legacy, hashlib.sha256(material).hexdigest()
        if model_id not in {"hess", "shadow_compare"}:
            raise ValueError(f"Unsupported control model: {model_id}")
        manifest = HessModelManifest.load(
            self.project_root / "configs" / "control_models" / "hess" / "manifest.yaml"
        )
        parameters = manifest.resolve_parameters(
            profile_id=profile_id,
            profile_version=profile_version,
            skill_level=skill_level,
        )
        mapping_updates: dict[str, float] = {}
        if self.hess_pitch_gain_ratio_per_n is not None:
            mapping_updates["pitch_gain_ratio_per_n"] = self.hess_pitch_gain_ratio_per_n
        if self.hess_pitch_sign is not None:
            mapping_updates["pitch_sign"] = self.hess_pitch_sign
        mapping = HessPitchMapping.model_validate(
            {**manifest.xplane_pitch_mapping.model_dump(), **mapping_updates}
        )
        selection: ControlSelection = (
            "hess" if model_id == "hess" else "shadow_compare"
        )
        control = build_control_model(
            selection=selection,
            legacy=legacy,
            hess_parameters=parameters,
            hess_mapping=mapping,
        )
        config_hash = hashlib.sha256(
            f"{parameters.configuration_hash}:{mapping.configuration_hash}".encode()
        ).hexdigest()
        return control, config_hash

    def emergency_stop(self, reason: str) -> None:
        if self.motor is not None:
            self.motor.emergency_stop(reason)

    async def _snapshot(self, adapter: AircraftAdapter) -> AircraftStateSnapshot:
        if self.state_source == "xpc":
            return await adapter.read_snapshot()
        if self.state_source != "fixture":
            raise ValueError("state_source must be fixture or xpc")
        return adapter.fixture_snapshot(
            {
                "attitude.pitch_deg": 0.0,
                "attitude.roll_deg": 0.0,
                "navigation.heading_deg": 74.0,
                "airspeed.indicated_kt": 0.0,
                "altitude.msl_ft": 1055.0,
                "vertical_speed.fpm": 0.0,
                "electrical.master": False,
                "avionics.master": False,
                "ignition.key_position": 0.0,
                "engine.throttle_ratio": 0.0,
                "engine.mixture_ratio": 0.0,
                "wing.flap_ratio": 0.0,
                "fuel.total_lb": 180.0,
                "simulator.time_s": 1.0,
                "lighting.beacon": False,
                "engine.fuel_pump": False,
                "engine.oil_pressure_psi": 55.0,
                "automation.autopilot_engaged": False,
                "pilot_input.pitch": 0.0,
                "pilot_input.roll": 0.0,
                "pilot_input.yaw": 0.0,
            }
        )

    @staticmethod
    def _scalar_signal(snapshot: AircraftStateSnapshot, name: str) -> float:
        value = snapshot.signals.get(name, 0.0)
        if isinstance(value, list | str):
            raise TypeError(f"Expected scalar numeric signal {name}, got {value!r}")
        return float(value)

    @staticmethod
    def _resolve_attention_target(parameters: dict[str, Any], step: Any) -> str:
        if "target" in parameters:
            return str(parameters["target"])
        source = parameters.get("target_from")
        if source == "current_sop_step.target_component":
            return str(step.target_component)
        return "checklist.current_item"

    @staticmethod
    def _handle_manual_request(
        step: Any,
        snapshot: AircraftStateSnapshot,
        motor: MotorModule,
        telemetry: CompositeTelemetry,
        run_id: str,
    ) -> None:
        actual = snapshot.signals.get(step.verification)
        expected = step.expected_state
        actions = step.action_sequence
        decision_id = behavior.point(
            "cognition", "checklist.manual_decision", source="shadow_production",
            rule_id="core.preflight.decide_and_act_or_advance",
            observed_sample_sequence=snapshot.sequence, evidence={step.verification: actual},
            decision=("verify" if not actions else "advance" if actual == expected
                      and len(actions) == 1 else "request_manual_action"),
        )
        if not actions:
            telemetry.emit(
                TelemetryEvent(
                    run_id=run_id,
                    event_type="sop.verify_no_action",
                    module="sop",
                    payload={
                        "step_id": step.step_id,
                        "actual": actual,
                        "expected": expected,
                        "result": "observed_shadow",
                    },
                )
            )
            return
        if actual == expected and len(actions) == 1:
            telemetry.emit(
                TelemetryEvent(
                    run_id=run_id,
                    event_type="sop.advance",
                    module="sop",
                    payload={"step_id": step.step_id, "reason": "state already satisfied"},
                )
            )
            return
        previous_event_id: str | None = None
        for action_index, action in enumerate(actions):
            request = DiscreteActionRequest(
                semantic_control=action.semantic_control,
                target_state=action.target_state,
                verification_signal=step.verification,
                reason=f"SOP state differs: actual={actual!r}, expected={expected!r}",
                source_rule_id="core.preflight.decide_and_act_or_advance",
                sop_step_id=step.step_id,
            )
            with behavior.span(
                "discrete", request.semantic_control, origin="shadow", sent=False,
                action_id=request.action_id, attempt=action_index + 1,
                target=request.target_state, actual=actual, rule_event_id=decision_id,
                planned_hold_s=action.hold_seconds,
            ):
                output = motor.execute_discrete(request)
            event = TelemetryEvent(
                run_id=run_id,
                event_type="cockpit_action.shadow",
                module="aircraft_adapter",
                payload={
                    **output,
                    "action_index": action_index,
                    "hold_seconds": action.hold_seconds,
                    "duration_ms": action.hold_seconds * 1000.0,
                    "source_rule_id": "core.preflight.decide_and_act_or_advance",
                    "sop_step_id": step.step_id,
                    "xpc_write": False,
                    "readback": actual,
                },
                causes=(previous_event_id,) if previous_event_id else (),
            )
            telemetry.emit(event)
            previous_event_id = event.event_id
