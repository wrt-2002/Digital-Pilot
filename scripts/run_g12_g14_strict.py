from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from digital_pilot import behavior
from digital_pilot.control.hess_config import (
    HessMissionControlConfig,
    HessModelManifest,
    HessPitchMapping,
)
from digital_pilot.control.mission import HessMissionController
from digital_pilot.control.roll_config import HessRollManifest, RollCalibration
from digital_pilot.flight_control import ControlledFlightXpcGateway, FlightControlAuthorityManager
from digital_pilot.full_mission import (
    FullMissionConfig,
    MissionPhaseState,
    effective_airspeed_kt,
    wrapped_heading_error,
)
from digital_pilot.mission_execution import FullMissionExecutor, JsonlMissionAudit
from digital_pilot.mission_metrics import write_mission_metrics
from digital_pilot.perception.mission_vision import DISPLAY_DATAREFS
from digital_pilot.perception.mission_vision_capture import MissionVisionRecorder
from digital_pilot.perception.timed_vision import VisionTimingConfig
from digital_pilot.provenance import (
    FlightSceneBaseline,
    FlightWriteAuthorization,
    capture_session_fingerprint,
    sha256_file,
)
from digital_pilot.settings import get_settings
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway
from digital_pilot.types import AircraftStateSnapshot

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml"
RUNS = ROOT / "test-results/runs"
Stage = Literal["G12", "G13", "G14"]


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _read_report(run_id: str, expected_stage: Stage) -> dict[str, Any]:
    path = RUNS / run_id / "reports" / "final_report.json"
    if not path.is_file():
        raise PermissionError(f"Prerequisite report is missing: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("stage") != expected_stage:
        raise PermissionError(f"Prerequisite report is not for {expected_stage}")
    if value.get("status") != "PASS":
        raise PermissionError(f"Prerequisite {expected_stage} is not PASS")
    return value


def _run_check(command: list[str]) -> dict[str, object]:
    completed = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "command": command,
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "passed": completed.returncode == 0,
    }


def run_dry_gate(
    run_id: str, config: FullMissionConfig, controller: HessMissionController | None = None,
) -> int:
    run = RUNS / run_id
    checks = [
        _run_check([sys.executable, "-m", "ruff", "check", "src", "tests", "scripts"]),
        _run_check([sys.executable, "-m", "mypy", "src/digital_pilot"]),
        _run_check(
            [
                sys.executable,
                "-m",
                "pytest",
                "tests/test_full_mission.py",
                "tests/test_flight_control.py",
                "tests/test_aircraft_adapter.py",
                "tests/test_roll_mission.py",
                "tests/test_hess_roll.py",
                "tests/test_lateral_guidance.py",
                "tests/test_roll_validation.py",
                "tests/test_roll_route.py",
                "tests/test_roll_metrics.py",
                "-q",
            ]
        ),
    ]
    passed = all(bool(item["passed"]) for item in checks)
    route = [waypoint.model_dump(mode="json") for waypoint in config.route.waypoints]
    report = {
        "run_id": run_id,
        "mode": "dry_run",
        "stage": "G12-G14-OFFLINE",
        "status": "PASS" if passed else "FAIL",
        "network_write_packets": 0,
        "configuration": {
            "id": config.config_id,
            "version": config.version,
            "validation_status": config.validation_status,
        },
        "roll_configuration": (
            {"manifest": controller.roll_channel.manifest.model_dump(mode="json"),
             "controller_hash": controller.roll_channel.configuration_hash,
             "aircraft_package_hash": controller.roll_channel.package_hash,
             "aircraft_file_sha256": controller.roll_channel.aircraft_file_hash,
             "live_write_ready": controller.live_write_ready}
            if controller is not None and controller.roll_channel is not None else None
        ),
        "route": route,
        "checks": checks,
        "conclusion": (
            "READY_FOR_STAGED_G12_LIVE_TEST" if passed else "NOT_READY_FOR_STAGED_G12_LIVE_TEST"
        ),
        "limitations": [
            "Dry-run PASS is not a G12, G13 or G14 live PASS.",
            "G14 remains structurally blocked until live G12 and both G13 cases pass.",
        ],
    }
    _write_json(run / "reports/final_report.json", report)
    _write_json(run / "evidence/offline_checks.json", checks)
    summary = f"""# G12-G14 offline strict gate

- RUN_ID: `{run_id}`
- Status: `{report["status"]}`
- Network write packets: `0`
- Configuration: `{config.config_id}@{config.version}`
- Validation status: `{config.validation_status}`
- Conclusion: `{report["conclusion"]}`

This result only authorizes the next staged G12 simulator test. It is not a flight-test PASS.
"""
    _write_text(run / "reports/G12-G14_offline_summary.md", summary)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed else 1


def _number(snapshot: AircraftStateSnapshot, signal: str) -> float:
    value = snapshot.signals.get(signal)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise PermissionError(f"Read-only scene signal is unavailable: {signal}")
    return float(value)


def _flag(snapshot: AircraftStateSnapshot, signal: str) -> bool:
    value = snapshot.signals.get(signal)
    if not isinstance(value, bool):
        raise PermissionError(f"Read-only scene signal is unavailable: {signal}")
    return value


def verify_live_checkpoint(
    snapshot: AircraftStateSnapshot,
    config: FullMissionConfig,
    stage: Stage,
    *,
    resume_after_start: bool = False,
    landing_debug: bool = False,
    discovery_mode: bool = False,
) -> str:
    problems: list[str] = []
    if snapshot.aircraft_id != config.aircraft_id:
        problems.append("loaded aircraft is not the approved Laminar C172SP")
    if _flag(snapshot, "automation.autopilot_engaged"):
        problems.append("autopilot is engaged")
    if _flag(snapshot, "simulator.paused"):
        problems.append("simulator is paused")
    if _number(snapshot, "weather.wind_speed_kt") > 1.0:
        problems.append("wind is outside the calm-paper scenario")
    temperature_tolerance_c = 2.0 if landing_debug or discovery_mode else 1.0
    frozen_landing_handoff = (
        landing_debug
        and _number(snapshot, "simulator.planepath_override") >= 0.5
    )
    if (
        not frozen_landing_handoff
        and abs(_number(snapshot, "weather.temperature_c") - 24.0)
        > temperature_tolerance_c
    ):
        problems.append(f"ambient temperature is outside 24 +/- {temperature_tolerance_c:g} deg C")
    if abs(_number(snapshot, "weather.sea_level_pressure_inhg") - 29.92) > 0.05:
        problems.append("sea-level pressure is outside 29.92 +/- 0.05 inHg")
    if _number(snapshot, "weather.visibility_m") < 10_000.0:
        problems.append("visibility is below 10,000 m")
    along, cross = config.runway.to_runway_frame(
        _number(snapshot, "position.latitude_deg"),
        _number(snapshot, "position.longitude_deg"),
    )
    if stage in {"G12", "G14"}:
        if abs(along) > 250.0 or abs(cross) > config.runway.width_m:
            problems.append("aircraft is not at the runway 08 threshold checkpoint")
        if not _flag(snapshot, "airframe.on_ground"):
            problems.append("aircraft is not verified on the runway")
        if _number(snapshot, "ground.speed_mps") > 0.05:
            problems.append("runway checkpoint requires the aircraft stationary")
        if _number(snapshot, "controls.parking_brake_ratio") < 0.95:
            problems.append("runway checkpoint requires the parking brake set")
        if resume_after_start:
            if not _flag(snapshot, "engine.running"):
                problems.append("after-start checkpoint requires the engine running")
            if not 500.0 <= _number(snapshot, "engine.rpm") <= 1200.0:
                problems.append("after-start checkpoint RPM must be within 500..1200")
            if _number(snapshot, "engine.oil_pressure_psi") < 20.0:
                problems.append("after-start checkpoint requires oil pressure")
            if abs(_number(snapshot, "ignition.key_position") - 3.0) > 0.01:
                problems.append("after-start checkpoint requires ignition BOTH")
            if _number(snapshot, "engine.mixture_ratio") < 0.98:
                problems.append("after-start checkpoint requires mixture rich")
            if not _flag(snapshot, "electrical.master"):
                problems.append("after-start checkpoint requires master on")
            if _flag(snapshot, "doors.cabin_open"):
                problems.append("after-start checkpoint requires cabin doors closed")
            if problems:
                raise PermissionError("; ".join(problems))
            return "cykf08.threshold.after_start"
        if _flag(snapshot, "engine.running"):
            problems.append("cold-dark checkpoint requires the engine stopped")
        if _flag(snapshot, "electrical.master"):
            problems.append("cold-dark checkpoint requires the master switch off")
        if _flag(snapshot, "avionics.master"):
            problems.append("cold-dark checkpoint requires avionics off")
        if _number(snapshot, "ignition.key_position") > 0.01:
            problems.append("cold-dark checkpoint requires ignition off")
        if _number(snapshot, "engine.throttle_ratio") > 0.02:
            problems.append("cold-dark checkpoint requires throttle idle")
        if _number(snapshot, "engine.mixture_ratio") > 0.02:
            problems.append("cold-dark checkpoint requires mixture cutoff")
        if _flag(snapshot, "doors.cabin_open"):
            problems.append("cold-dark checkpoint requires cabin doors closed")
        if _number(snapshot, "fuel.total_lb") < 80.0:
            problems.append("cold-dark checkpoint requires at least 80 lb of fuel")
        if problems:
            raise PermissionError("; ".join(problems))
        return "cykf08.threshold.cold_dark"
    agl = _number(snapshot, "altitude.agl_ft")
    airspeed = effective_airspeed_kt(snapshot)
    if landing_debug:
        checkpoint = config.landing_debug_checkpoint
        waypoint = next(
            item for item in config.route.waypoints if item.waypoint_id == checkpoint.waypoint_id
        )
        target_along, target_cross = config.runway.to_runway_frame(
            waypoint.latitude_deg,
            waypoint.longitude_deg,
        )
        distance = ((along - target_along) ** 2 + (cross - target_cross) ** 2) ** 0.5
        if distance > checkpoint.position_tolerance_m:
            problems.append(
                "landing-debug aircraft must be at the return.final checkpoint "
                f"(distance {distance:.1f} m)"
            )
        if abs(_number(snapshot, "altitude.msl_ft") - waypoint.altitude_ft) > (
            checkpoint.altitude_tolerance_ft
        ):
            problems.append("landing-debug altitude does not match full-mission final intercept")
        if abs(airspeed - waypoint.target_airspeed_kt) > checkpoint.airspeed_tolerance_kt:
            problems.append("landing-debug airspeed does not match full-mission final intercept")
        heading_error = wrapped_heading_error(
            config.targets.runway_heading_deg,
            _number(snapshot, "navigation.heading_deg"),
        )
        if abs(heading_error) > checkpoint.heading_tolerance_deg:
            problems.append("landing-debug heading is outside the runway intercept tolerance")
        vertical_speed = _number(snapshot, "vertical_speed.fpm")
        if not (
            checkpoint.vertical_speed_min_fpm <= vertical_speed <= checkpoint.vertical_speed_max_fpm
        ):
            problems.append("landing-debug vertical speed is outside the checkpoint envelope")
        if abs(_number(snapshot, "attitude.pitch_deg")) > checkpoint.maximum_abs_pitch_deg:
            problems.append("landing-debug pitch attitude is outside the checkpoint envelope")
        if abs(_number(snapshot, "attitude.roll_deg")) > checkpoint.maximum_abs_bank_deg:
            problems.append("landing-debug bank attitude is outside the checkpoint envelope")
        if _number(snapshot, "wing.flap_ratio") > checkpoint.maximum_flap_ratio:
            problems.append("landing-debug checkpoint requires flaps up before approach entry")
        throttle = _number(snapshot, "engine.throttle_ratio")
        if not checkpoint.throttle_minimum <= throttle <= checkpoint.throttle_maximum:
            problems.append("landing-debug throttle is outside the checkpoint envelope")
        if _number(snapshot, "engine.mixture_ratio") < 0.98:
            problems.append("landing-debug checkpoint requires mixture rich")
        frozen_airborne_handoff = (
            _number(snapshot, "simulator.planepath_override") >= 0.5
            and agl >= 500.0
            and abs(airspeed - waypoint.target_airspeed_kt) <= checkpoint.airspeed_tolerance_kt
        )
        if _flag(snapshot, "airframe.on_ground") and not frozen_airborne_handoff:
            problems.append("landing-debug checkpoint requires the aircraft airborne")
        if not _flag(snapshot, "engine.running"):
            problems.append("landing-debug checkpoint requires the engine running")
        if problems:
            raise PermissionError("; ".join(problems))
        return "cykf08.rwy08.return_final.landing_debug"
    if not 500.0 <= agl <= 2000.0:
        problems.append("G13 approach checkpoint AGL must be within 500..2000 ft")
    if not 55.0 <= airspeed <= 85.0:
        problems.append("G13 approach checkpoint airspeed must be within 55..85 kt")
    if abs(cross) > 750.0 or not -12_000.0 <= along <= -1_000.0:
        problems.append("aircraft is not on the approved runway 08 approach checkpoint")
    if not _flag(snapshot, "engine.running"):
        problems.append("G13 approach checkpoint requires the engine running")
    if problems:
        raise PermissionError("; ".join(problems))
    return "cykf08.rwy08.approach"


def _scene(
    config: FullMissionConfig, checkpoint_id: str, failure_profile: str
) -> FlightSceneBaseline:
    return FlightSceneBaseline(
        simulator_desktop_only=True,
        aircraft_id=config.aircraft_id,
        airport_icao=config.airport_icao,
        runway_id=config.runway.runway_id,
        checkpoint_id=checkpoint_id,
        scenario_id=config.config_id,
        scenario_version=config.version,
        weather_profile_id="xu2024.cykf.clear_calm_24c",
        payload_profile_id="c172sp.standard",
        center_of_gravity_profile_id="c172sp.standard",
        failure_profile_id=failure_profile,
        multiplayer_disabled=True,
        external_systems_disconnected=True,
        no_control_conflict=True,
        emergency_stop_ready=True,
        operator_monitoring=True,
        emergency_stop_method="Ctrl+C then local flight emergency-stop handler",
    )


def _build_controller(
    args: argparse.Namespace, config: FullMissionConfig,
    *, package: AircraftPackage | None = None,
) -> HessMissionController | None:
    roll_path = getattr(args, "hess_roll_manifest", None)
    offline = bool(getattr(args, "dry_run", False) or getattr(args, "describe_controller", False))
    if roll_path is None and (
        getattr(args, "roll_calibration", None) is not None
        or getattr(args, "approve_hess_roll_live_test", False)
    ):
        raise ValueError("Roll calibration/approval requires --hess-roll-manifest")
    if args.control_model == "legacy":
        if roll_path is not None:
            raise ValueError("--hess-roll-manifest requires --control-model hess")
        return None
    if not offline and not args.approve_hess_live_test:
        raise PermissionError("Live Hess control requires --approve-hess-live-test")
    if not offline and not args.hess_calibration_id:
        raise PermissionError("Live Hess control requires --hess-calibration-id")
    manifest = HessModelManifest.load(ROOT / "configs/control_models/hess/manifest.yaml")
    parameters = manifest.resolve_parameters(
        profile_id="reference_standard_pilot",
        profile_version="1.0.0",
        skill_level="experienced",
    )
    mapping = HessPitchMapping(
        pitch_gain_ratio_per_n=args.hess_pitch_gain_ratio_per_n,
        pitch_sign=args.hess_pitch_sign,
        pitch_limit=args.hess_pitch_limit,
        pitch_rate_limit_per_s=args.hess_pitch_rate_limit_per_s,
    )
    mission_control_updates: dict[str, object] = {}
    if args.hess_composition is not None:
        mission_control_updates["composition"] = args.hess_composition
    if args.hess_authority_fraction is not None:
        mission_control_updates["authority_fraction"] = args.hess_authority_fraction
    if args.hess_authority_ramp_s is not None:
        mission_control_updates["authority_ramp_s"] = args.hess_authority_ramp_s
    if args.hess_residual_limit is not None:
        mission_control_updates["residual_pitch_limit"] = args.hess_residual_limit
    if args.hess_final_pitch_rate_limit_per_s is not None:
        mission_control_updates["final_pitch_rate_limit_per_s"] = (
            args.hess_final_pitch_rate_limit_per_s
        )
    if args.hess_final_pitch_acceleration_limit_per_s2 is not None:
        mission_control_updates["final_pitch_acceleration_limit_per_s2"] = (
            args.hess_final_pitch_acceleration_limit_per_s2
        )
    if args.hess_force_limit_warning_s is not None:
        mission_control_updates["continuous_force_limit_warning_s"] = (
            args.hess_force_limit_warning_s
        )
    mission_control = HessMissionControlConfig.model_validate(
        {
            **manifest.mission_control.model_dump(mode="python"),
            **mission_control_updates,
        }
    )
    roll_manifest = HessRollManifest.load(roll_path) if roll_path is not None else None
    calibration_path = getattr(args, "roll_calibration", None)
    roll_calibration = None
    if calibration_path is not None:
        if roll_manifest is None:
            raise ValueError("Roll calibration requires a roll manifest")
        calibration_data = json.loads(calibration_path.read_text(encoding="utf-8"))
        evidence = Path(calibration_data["evidence_path"])
        if not evidence.is_absolute():
            calibration_data["evidence_path"] = str((calibration_path.parent / evidence).resolve())
        roll_calibration = RollCalibration.model_validate(calibration_data)
    if roll_manifest is not None and package is None:
        package = _aircraft_package(args)
    return HessMissionController(
        config,
        parameters,
        mapping,
        control_period_s=1.0 / args.sample_hz,
        live_write_approved=not offline,
        calibration_id=args.hess_calibration_id,
        mission_control=mission_control,
        roll_manifest=roll_manifest,
        roll_calibration=roll_calibration,
        roll_live_write_approved=(
            not offline and getattr(args, "approve_hess_roll_live_test", False)
        ),
        aircraft_package_hash=package.content_hash if package is not None else None,
        aircraft_file_hash=sha256_file(get_settings().c172sp_acf_path),
    )


def _aircraft_package(args: argparse.Namespace) -> AircraftPackage:
    root = ROOT / "configs/aircraft/xplane11.laminar.c172sp.steam"
    package = AircraftPackage.load(root)
    if getattr(args, "hess_roll_manifest", None) is not None:
        package = package.with_state_extension(root / "lateral_state.yaml")
    return package


async def execute_live(args: argparse.Namespace, config: FullMissionConfig) -> int:
    stage: Stage = args.execute_stage
    if args.landing_debug and (stage != "G13" or not args.discovery_mode or args.case != "landing"):
        raise PermissionError(
            "--landing-debug requires --execute-stage G13 --case landing --discovery-mode"
        )
    if args.continue_through_landing and (stage != "G12" or not args.discovery_mode):
        raise PermissionError("--continue-through-landing is only allowed for G12 discovery mode")
    run = RUNS / args.run_id
    g12_passed = False
    g13_passed = False
    prerequisite_reports: list[dict[str, Any]] = []
    if stage in {"G13", "G14"} and not args.landing_debug:
        if not args.g12_run:
            raise PermissionError(f"{stage} requires --g12-run")
        prerequisite_reports.append(_read_report(args.g12_run, "G12"))
        g12_passed = True
    if stage == "G14":
        if not args.g13_landing_run or not args.g13_go_around_run:
            raise PermissionError("G14 requires both G13 landing and go-around run IDs")
        landing = _read_report(args.g13_landing_run, "G13")
        go_around = _read_report(args.g13_go_around_run, "G13")
        if {landing.get("case"), go_around.get("case")} != {"landing", "go-around"}:
            raise PermissionError("G14 prerequisites must cover landing and go-around")
        prerequisite_reports.extend((landing, go_around))
        g13_passed = True
        config = config.model_copy(update={"validation_status": "live_validated"})
    package = _aircraft_package(args)
    reader = ReadOnlyXpcGateway()
    adapter = AircraftAdapter(package, reader)
    initial = await adapter.read_snapshot()
    if args.resume_after_start and (stage != "G12" or not args.discovery_mode):
        raise PermissionError("--resume-after-start is only allowed for G12 discovery mode")
    checkpoint = verify_live_checkpoint(
        initial,
        config,
        stage,
        resume_after_start=args.resume_after_start,
        landing_debug=args.landing_debug,
        discovery_mode=args.discovery_mode,
    )
    failure_profile = "forced_unstable_approach" if args.case == "go-around" else "none"
    scene = _scene(config, checkpoint, failure_profile)
    fingerprint = capture_session_fingerprint(
        ROOT,
        args.run_id,
        scene,
        aircraft_id=config.aircraft_id,
        aircraft_package_version=package.version,
        test_mode=(
            "controlled_flight_g13_landing_debug"
            if args.landing_debug
            else f"controlled_flight_{stage.lower()}"
        ),
        random_seed=args.seed,
    )
    controller = _build_controller(args, config, package=package)
    if controller is not None and not controller.live_write_ready:
        raise PermissionError("Hess controller lacks matching live calibration or approval")
    if controller is not None and controller.roll_channel is not None:
        _write_json(run / "evidence/roll_configuration.json", {
            "manifest": controller.roll_channel.manifest.model_dump(mode="json"),
            "configuration_hash": controller.roll_channel.configuration_hash,
            "aircraft_package_hash": package.content_hash,
            "aircraft_file_sha256": controller.roll_channel.aircraft_file_hash,
            "calibration": (
                controller.roll_channel.calibration.model_dump(mode="json")
                if controller.roll_channel.calibration else None
            ),
        })
    expected_arm = f"ARM {args.run_id}"
    entered = input(
        f"Read-only preflight PASS. Type exactly '{expected_arm}' to create flight authority: "
    ).strip()
    if entered != expected_arm:
        raise PermissionError("Local RUN_ID-bound arming confirmation did not match")
    authorization = FlightWriteAuthorization(
        run_id=args.run_id,
        basis="standing_instruction",
        received_at=datetime.now(UTC),
        allowed_stages=("G12", "G13", "G14"),
        aircraft_id=config.aircraft_id,
        scene=scene,
        standing_instruction=entered,
        operator="local_project_operator",
    )
    authority = FlightControlAuthorityManager()
    gateway = ControlledFlightXpcGateway(authority.manager_id)
    vision_mode = args.mission_vision
    recorder = None
    if vision_mode != "off":
        vision_path = ROOT / "configs/aircraft" / config.aircraft_id / "vision_timing.yaml"
        recorder = MissionVisionRecorder(
            run / f"evidence/telemetry/{stage}/vision",
            VisionTimingConfig.load(vision_path),
            vision_mode,
            provenance={
                "run_id": args.run_id, "stage": stage, "case": args.case,
                "discovery_mode": args.discovery_mode, "sample_hz": args.sample_hz,
                "aircraft_id": config.aircraft_id, "aircraft_package_hash": package.content_hash,
                "aircraft_file_sha256": sha256_file(get_settings().c172sp_acf_path),
                "mission_configuration_sha256": sha256_file(args.config),
                "vision_configuration_sha256": sha256_file(vision_path),
                "display_datarefs": DISPLAY_DATAREFS,
            },
        )
    live_adapter = AircraftAdapter(
        package, gateway, observation_datarefs=DISPLAY_DATAREFS if recorder is not None else None
    )
    audit_path = run / f"evidence/telemetry/{stage}/mission_audit.jsonl"
    executor = FullMissionExecutor(
        config,
        stage,
        authority,
        gateway,
        live_adapter.read_snapshot,
        JsonlMissionAudit(audit_path),
        sample_hz=args.sample_hz,
        controller=controller,
        vision_observer=recorder.record if recorder is not None else None,
    )
    _write_json(
        run / "session.json",
        {
            **fingerprint.model_dump(mode="json"),
            "flight_scene": scene.model_dump(mode="json"),
            "authorization": authorization.model_dump(mode="json"),
            "configuration": config.model_dump(mode="json"),
            "control_model": {
                "id": args.control_model,
                "hess_calibration_id": args.hess_calibration_id,
                "hess_live_test_approved": args.approve_hess_live_test,
                "hess_mission_control": (
                    controller.mission_control.model_dump(mode="json")
                    if controller is not None
                    else None
                ),
            },
            "initial_state": initial.model_dump(mode="json"),
            "prerequisites": prerequisite_reports,
        },
    )
    with (
        behavior.capture(
            run, args.run_id, f"{stage}:{args.case}", stage=stage, case=args.case,
            sample_hz=args.sample_hz, fingerprint=fingerprint.immutable_digest,
            control_model=args.control_model, vision_timing=vision_mode,
            mission_configuration_sha256=sha256_file(args.config),
        ),
        recorder if recorder is not None else nullcontext(),
    ):
        result = await executor.run(
            authorization,
            scene,
            fingerprint_matches=True,
            prerequisite_g12_passed=g12_passed,
            prerequisite_g13_passed=g13_passed,
            continue_advisory_failures=args.discovery_mode,
            continue_through_landing=args.continue_through_landing,
            landing_debug=args.landing_debug,
            resume_phase=(MissionPhaseState.BEFORE_TAKEOFF if args.resume_after_start else None),
        )
        if recorder is not None:
            recorder.outcome = result
        behavior.annotation(run_status=result.status, final_phase=result.final_phase,
                            authority_released=result.authority_released, reasons=result.reasons)
    completed = result.status in {"PASS", "COMPLETED_WITH_DEVIATIONS"}
    report_status = "DEBUG_COMPLETE" if args.landing_debug and completed else result.status
    metrics = write_mission_metrics(
        audit_path,
        config,
        run / "reports",
        mission_status=report_status,
    )
    report = {
        "run_id": args.run_id,
        "stage": stage,
        "control_model": args.control_model,
        "hess_calibration_id": args.hess_calibration_id,
        "hess_mission_control": (
            controller.mission_control.model_dump(mode="json")
            if controller is not None
            else None
        ),
        "case": args.case,
        "demo_scope": (
            "landing_debug_from_return_final"
            if args.landing_debug
            else (
                "takeoff_cruise_return_landing"
                if args.continue_through_landing
                else "stage_default"
            )
        ),
        "debug_mode": args.landing_debug,
        "status": report_status,
        "result": result.model_dump(mode="json"),
        "control_metrics": {
            "verdict": metrics["verdict"],
            "control_samples": metrics["control_samples"],
            "state_capture_completeness": metrics["state_capture_completeness"],
            "full_flow_complete": metrics["full_flow_complete"],
            "acceptance_summary": metrics["acceptance_summary"],
            "json": "reports/control_metrics.json",
            "markdown": "reports/control_metrics.md",
            "timeseries": "reports/control_timeseries.csv",
        },
        "control_safely_released": result.authority_released,
        "P0": 0 if completed else 1,
        "P1": len(result.reasons) if completed else 0,
        "conclusion": (
            "LANDING_DEBUG_COMPLETE_NOT_GATE_PASS"
            if args.landing_debug and completed
            else f"{stage}_{result.status}"
        ),
    }
    _write_json(run / "reports/final_report.json", report)
    _write_text(
        run / f"reports/{stage}_controlled_flight.md",
        f"# {stage} controlled flight\n\n"
        f"- RUN_ID: `{args.run_id}`\n"
        f"- Case: `{args.case}`\n"
        f"- Status: `{report_status}`\n"
        f"- Landing debug: `{args.landing_debug}`\n"
        f"- Control released: `{result.authority_released}`\n"
        f"- Control writes: `{result.control_writes}`\n"
        f"- Discrete writes: `{result.discrete_writes}`\n"
        f"- Metrics verdict: `{metrics['verdict']}`\n"
        f"- Metrics checks: `{metrics['acceptance_summary']}`\n",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if completed else 1


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="CYKF runway 08 G12-G14 strict runner")
    mode = value.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--describe-controller", action="store_true",
                      help="Print the exact roll configuration hash without network access")
    mode.add_argument("--execute-stage", choices=("G12", "G13", "G14"))
    value.add_argument("--run-id", required=True)
    value.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    value.add_argument("--case", choices=("nominal", "landing", "go-around"), default="nominal")
    value.add_argument("--seed", type=int, default=20240808)
    value.add_argument("--sample-hz", type=float, default=10.0)
    value.add_argument(
        "--mission-vision", choices=("off", "fixed", "emma"), default="off",
        help="Enable passive instrument monitoring and raw visual recording",
    )
    value.add_argument(
        "--control-model", choices=("legacy", "hess"), default="legacy"
    )
    value.add_argument("--hess-pitch-gain-ratio-per-n", type=float)
    value.add_argument("--hess-pitch-sign", type=float, choices=(-1.0, 1.0))
    value.add_argument("--hess-pitch-limit", type=float, default=0.30)
    value.add_argument("--hess-pitch-rate-limit-per-s", type=float)
    value.add_argument(
        "--hess-composition",
        choices=("residual_over_legacy", "direct"),
        help="Override the manifest Hess/legacy pitch composition",
    )
    value.add_argument("--hess-authority-fraction", type=float)
    value.add_argument("--hess-authority-ramp-s", type=float)
    value.add_argument("--hess-residual-limit", type=float)
    value.add_argument("--hess-final-pitch-rate-limit-per-s", type=float)
    value.add_argument("--hess-final-pitch-acceleration-limit-per-s2", type=float)
    value.add_argument("--hess-force-limit-warning-s", type=float)
    value.add_argument("--hess-calibration-id")
    value.add_argument("--hess-roll-manifest", type=Path)
    value.add_argument("--roll-calibration", type=Path)
    value.add_argument("--approve-hess-roll-live-test", action="store_true")
    value.add_argument(
        "--approve-hess-live-test",
        action="store_true",
        help="Approve the supplied identified Hess mapping for this simulator-only run",
    )
    value.add_argument(
        "--discovery-mode",
        action="store_true",
        help="Continue explicitly advisory procedure deviations; hard safety gates remain active",
    )
    value.add_argument("--resume-after-start", action="store_true")
    value.add_argument(
        "--landing-debug",
        action="store_true",
        help=(
            "G13 discovery only: start at the configured return.final checkpoint "
            "and exercise approach through shutdown without claiming a gate PASS"
        ),
    )
    value.add_argument(
        "--continue-through-landing",
        action="store_true",
        help=(
            "G12 discovery only: continue after cruise through return, landing, "
            "rollout, stop, and shutdown"
        ),
    )
    value.add_argument("--g12-run")
    value.add_argument("--g13-landing-run")
    value.add_argument("--g13-go-around-run")
    return value


def main() -> int:
    args = parser().parse_args()
    config = FullMissionConfig.load(args.config)
    if args.describe_controller:
        controller = _build_controller(args, config)
        if controller is None or controller.roll_channel is None:
            raise ValueError("--describe-controller requires Hess and a roll manifest")
        lateral = controller.roll_channel
        print(json.dumps({
            "controller_hash": lateral.configuration_hash,
            "aircraft_package_hash": lateral.package_hash,
            "aircraft_file_sha256": lateral.aircraft_file_hash,
            "manifest": lateral.manifest.model_dump(mode="json"),
            "network_write_packets": 0,
            "live_write_authorized": False,
        }, ensure_ascii=False, indent=2))
        return 0
    if args.dry_run:
        controller = _build_controller(args, config)
        return run_dry_gate(args.run_id, config, controller)
    try:
        return asyncio.run(execute_live(args, config))
    except KeyboardInterrupt:
        print("Operator interruption received; verify X-Plane safe state before continuing.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
