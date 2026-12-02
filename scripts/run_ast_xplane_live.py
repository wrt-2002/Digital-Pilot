"""AST four-axis exercises on an isolated loopback X-Plane 11 test bench."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from digital_pilot.ast_approach import (
    SCENARIOS,
    ApproachId,
    prepare_approach,
    run_approach,
    verify_approach_start,
)
from digital_pilot.ast_live import (
    CROSSWIND_LIMIT_KT,
    OBSERVATIONS,
    AstAuthorization,
    AstCalibration,
    AstExercise,
    AstFingerprint,
    AstOperation,
    load_controller,
    load_mission,
    release_snapshot,
    runway_position,
    verify_start,
)
from digital_pilot.control.c172_ias import C172_STEAM_ID
from digital_pilot.flight_control import ControlledFlightXpcGateway, FlightControlAuthorityManager
from digital_pilot.provenance import FlightSceneBaseline
from digital_pilot.settings import get_settings
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "test-results/runs"
KNOWN_ACF = "de1123b33507f3b28dac7fe424457b6586009ce26b5ff4f4f431e07f38aac2b5"
KNOWN_IAS_LUA = "a7e9027619066edd00ccfc1a132573c1f9352728b6dda660956fe541b0b11927"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def json_write(path: Path, document: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )


def source_fingerprint() -> tuple[str, str]:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    paths = (
        Path(__file__),
        *sorted((ROOT / "src/digital_pilot").rglob("*.py")),
    )
    sha = hashlib.sha256()
    for path in paths:
        sha.update(bytes.fromhex(digest(path)))
    return head, sha.hexdigest()


def load_arm(args: argparse.Namespace, operation: AstOperation) -> AstAuthorization:
    if args.authorization is None:
        raise PermissionError("A local, operator-supplied RUN_ID authorization file is required")
    text = args.authorization.read_text(encoding="utf-8-sig").strip()
    campaign = None
    if text.startswith("{"):
        campaign = json.loads(text)
        if (
            campaign.get("simulator_only") is not True
            or campaign.get("airport") != "CYKF"
            or campaign.get("runway") != "26"
            or operation not in campaign.get("operations", [])
            or not campaign.get("user_instruction")
        ):
            raise PermissionError("The local campaign grant does not cover this operation")
    profile = {
        "1B": "native_crosswind_from_right",
        "2A": "native_light_headwind",
        "2B": "native_left_crosswind_gust_boundary",
        "2B_LANDING": "native_left_crosswind_recoverable_gust",
    }
    scene = FlightSceneBaseline(
        simulator_desktop_only=True,
        aircraft_id=C172_STEAM_ID,
        airport_icao="CYKF",
        runway_id="26",
        checkpoint_id=(
            "airborne_approach_intercept"
            if operation.removeprefix("reset_") in SCENARIOS
            else "braked_engine_running_near_threshold"
        ),
        scenario_id=f"AST_{operation}",
        scenario_version="1.0.0",
        weather_profile_id=profile.get(operation.removeprefix("reset_"), "calm"),
        payload_profile_id="current_stock_c172",
        center_of_gravity_profile_id="current_stock_c172",
        failure_profile_id="none",
        multiplayer_disabled=True,
        external_systems_disconnected=True,
        no_control_conflict=True,
        emergency_stop_ready=True,
        operator_monitoring=True,
        emergency_stop_method="X-Plane pause key and simulator controls; Ctrl+C for runner release",
    )
    authorization = AstAuthorization(
        run_id=args.run_id,
        operation=operation,
        basis="standing_instruction" if campaign else "explicit_current_message",
        received_at=(
            datetime.fromisoformat(campaign["received_at_utc"])
            if campaign
            else datetime.fromtimestamp(args.authorization.stat().st_mtime, UTC)
        ),
        aircraft_id=C172_STEAM_ID,
        scene=scene,
        exact_text=None if campaign else text,
    )
    if campaign:
        authorization = authorization.model_copy(
            update={"standing_instruction": authorization.expected_text}
        )
    if not authorization.valid:
        raise PermissionError(
            f"Operator confirmation missing or expired. Expected: {authorization.expected_text}"
        )
    return authorization


def verify_calibration(path: Path | None, fingerprint: AstFingerprint) -> None:
    if path is None:
        raise PermissionError("AST live control requires a successful matching ground calibration")
    calibration = AstCalibration.model_validate_json(path.read_text(encoding="utf-8"))
    if calibration.fingerprint != fingerprint:
        raise PermissionError(
            "Calibration does not match the current configuration, software and aircraft"
        )
    if digest(path.with_name("flight.jsonl")) != calibration.evidence_sha256:
        raise PermissionError("Calibration audit hash does not match")
    release = json.loads(path.with_name("release_state.json").read_text(encoding="utf-8"))
    if release.get("run_id") != calibration.run_id or release.get("verified") is not True:
        raise PermissionError("Calibration did not verify release")
    if (
        set(calibration.readback_max_error) != {"pitch", "roll", "yaw", "throttle"}
        or any(not 0 <= value <= 0.035 for value in calibration.readback_max_error.values())
        or set(calibration.surface_response) != {"pitch", "roll", "yaw"}
        or any(
            len(row) != 32 or not all(map(math.isfinite, row)) or max(map(abs, row)) < 0.5
            for row in calibration.surface_response.values()
        )
    ):
        raise PermissionError("Calibration coverage or measured response is incomplete")


def verify_flight_gate(run_id: str | None, expected: AstOperation) -> None:
    if run_id is None or not re.fullmatch(r"AST-LIVE-[0-9]{8}-[0-9A-Za-z]{2,12}", run_id):
        raise PermissionError(f"A matching {expected} pass record is required")
    root = RUNS / run_id
    report = json.loads((root / "report.json").read_text(encoding="utf-8"))
    release = json.loads((root / "release_state.json").read_text(encoding="utf-8"))
    if (
        report.get("run_id") != run_id
        or report.get("operation") != expected
        or report.get("status") != "PASS"
        or release.get("verified") is not True
        or (
            expected in {"1A", "1B"}
            and report.get("measurements", {}).get("liftoff_verified") is not True
        )
        or (
            expected == "2A"
            and report.get("measurements", {}).get("stable_reacquisition_agl_ft") is None
        )
        or report.get("audit_sha256") != digest(root / "flight.jsonl")
    ):
        raise PermissionError(f"The {expected} prerequisite has not passed with verified release")


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    if settings.xpc_host != "127.0.0.1" or settings.xpc_port != 49009:
        raise PermissionError("AST only allows the local XPlaneConnect endpoint")
    plane = settings.c172sp_acf_path
    lua = plane.parent / "plugins/xlua/scripts/c172_IAS/c172_IAS.lua"
    if digest(plane) != KNOWN_ACF or digest(lua) != KNOWN_IAS_LUA:
        raise PermissionError(
            "Installed C172 ACF or IAS model does not match the reviewed fingerprint"
        )
    log = (settings.xplane_root / "Log.txt").read_text(encoding="utf-8", errors="replace")
    load_marker = "Loading airplane number 0 with "
    active_paths = [
        line.split(load_marker, 1)[1].strip() for line in log.splitlines() if load_marker in line
    ]
    if not active_paths or (settings.xplane_root / active_paths[-1]).resolve() != plane.resolve():
        raise PermissionError("X-Plane session log does not confirm the active reviewed C172SP ACF")
    root = ROOT / "configs/aircraft" / C172_STEAM_ID
    package = AircraftPackage.load(root).with_state_extension(root / "lateral_state.yaml")
    reader = ReadOnlyXpcGateway(timeout_s=0.20, connection_attempts=1)
    adapter = AircraftAdapter(package, reader, observation_datarefs=OBSERVATIONS)
    mission, config = load_mission(ROOT), load_controller(ROOT)
    initial = await adapter.read_snapshot()
    approach_name = cast("ApproachId | None", args.setup_approach or args.execute_approach)
    scenario = SCENARIOS[approach_name] if approach_name is not None else None
    if scenario is not None and args.execute_approach:
        verify_approach_start(mission, scenario, initial)
    elif scenario is None and not (args.reset_takeoff or args.reset_crosswind):
        verify_start(
            mission,
            initial,
            allow_paused=True,
            maximum_wind_kt=(
                CROSSWIND_LIMIT_KT if args.execute_1b or args.calibrate_crosswind else 0.5
            ),
        )
    start_state = await release_snapshot(reader)
    if start_state["override_planepath"] != [0] * 20:
        raise PermissionError("Initial position override readback is not neutral")
    git_sha, harness_sha = source_fingerprint()
    fingerprint = AstFingerprint(
        controller_sha256=config.configuration_hash,
        aircraft_package_sha256=package.content_hash,
        aircraft_sha256=digest(plane),
        ias_lua_sha256=digest(lua),
        xplane_sha256=digest(settings.xplane_root / "X-Plane.exe"),
        xpc_plugin_sha256=digest(settings.xpc_plugin_path),
        mission_sha256=digest(ROOT / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml"),
        git_commit_sha=git_sha,
        harness_sha256=harness_sha,
    )
    if args.preflight:
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "simulator_writes": 0,
                    "runway_along_cross_m": runway_position(mission, initial),
                    "fingerprint": fingerprint.model_dump(),
                    "observed": start_state,
                },
                indent=2,
            )
        )
        return 0
    if subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], cwd=ROOT).returncode != 0:
        raise PermissionError("Commit tracked changes before arming AST live or calibration")
    operation: AstOperation
    if args.setup_approach:
        operation = cast("AstOperation", f"reset_{args.setup_approach}")
    elif args.execute_approach:
        operation = cast("AstOperation", args.execute_approach)
    elif args.reset_crosswind:
        operation = "reset_1B"
    elif args.reset_takeoff:
        operation = "reset"
    elif args.calibrate or args.calibrate_crosswind:
        operation = "calibration"
    elif args.execute_1b:
        operation = "1B"
    else:
        operation = "1A"
    authorization = load_arm(args, operation)
    if args.reset_crosswind or args.execute_1b:
        verify_flight_gate(args.prior_1a, "1A")
    if scenario is not None:
        verify_flight_gate(args.prior_1b, "1B")
        if scenario.scenario_id.startswith("2B"):
            verify_flight_gate(args.prior_2a, "2A")
    if args.execute_1a or args.execute_1b or args.execute_approach:
        verify_calibration(args.calibration, fingerprint)

    run_dir = RUNS / args.run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    json_write(
        run_dir / "session.json",
        {
            "run_id": args.run_id,
            "operation": operation,
            "scene_digest": authorization.scene.immutable_digest,
            "authorized_at": authorization.received_at.isoformat(),
            "authorization_basis": authorization.basis,
            "fingerprint": fingerprint.model_dump(),
            "initial_snapshot": initial.model_dump(mode="json"),
        },
    )
    audit_path = run_dir / "flight.jsonl"
    with audit_path.open("x", encoding="utf-8", newline="\n") as stream:

        def audit(event: dict[str, Any]) -> None:
            stream.write(json.dumps(event, allow_nan=False, ensure_ascii=False) + "\n")
            stream.flush()

        authority = FlightControlAuthorityManager()
        gateway = ControlledFlightXpcGateway(authority.manager_id, timeout_s=0.20)
        exercise = AstExercise(
            mission, config, authority, gateway, reader, adapter.read_snapshot, audit, args.run_id
        )
        exercise.latest_snapshot = initial
        audit({"event": "armed", "run_id": args.run_id, "operation": operation})
        authority.request_lease(authorization, "G12", ttl_s=480, max_writes=2000)
        report: dict[str, Any] = {"run_id": args.run_id, "operation": operation, "status": "FAIL"}
        try:
            if args.setup_approach and scenario is not None:
                report["measurements"] = await prepare_approach(exercise, scenario)
            elif args.execute_approach and scenario is not None:
                report["measurements"] = await run_approach(exercise, authorization, scenario)
            elif args.reset_takeoff or args.reset_crosswind:
                report["measurements"] = await exercise.reset_takeoff(
                    crosswind=args.reset_crosswind
                )
            elif args.calibrate or args.calibrate_crosswind:
                report["measurements"] = await exercise.calibrate(
                    crosswind=args.calibrate_crosswind
                )
            else:
                report["measurements"] = await exercise.takeoff(authorization)
            report["status"] = "PASS"
        except (asyncio.CancelledError, KeyboardInterrupt):
            report["error"] = "Operator interrupted the test"
        except Exception as error:
            report["error"] = f"{type(error).__name__}: {error}"
        finally:
            release = await exercise.release()
            json_write(run_dir / "release_state.json", release)
            report["safe_release_verified"] = release["verified"]
            if not release["verified"]:
                report["status"] = "FAIL"
            report.update(
                control_writes=exercise.control_writes,
                independently_verified_writes=exercise.verified_writes,
                maximum_axis_readback_error=exercise.max_error,
                last_aircraft_observation=(
                    exercise.latest_snapshot.model_dump(mode="json")
                    if exercise.latest_snapshot is not None
                    else None
                ),
            )
    report["audit_sha256"] = digest(audit_path)
    if (args.calibrate or args.calibrate_crosswind) and report["status"] == "PASS":
        measurements = report["measurements"]
        calibration = AstCalibration(
            run_id=args.run_id,
            fingerprint=fingerprint,
            safe_release_verified=True,
            evidence_sha256=report["audit_sha256"],
            readback_max_error=exercise.max_error,
            surface_response=measurements["surface_response"],
            throttle_rpm_increase=measurements["throttle_rpm_increase"],
        )
        json_write(run_dir / "calibration.json", calibration.model_dump(mode="json"))
    json_write(run_dir / "report.json", report)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--preflight", action="store_true")
    modes.add_argument("--calibrate", action="store_true")
    modes.add_argument("--calibrate-crosswind", action="store_true")
    modes.add_argument("--reset-takeoff", action="store_true")
    modes.add_argument("--execute-1a", action="store_true")
    modes.add_argument("--execute-1b", action="store_true")
    modes.add_argument("--setup-approach", choices=tuple(SCENARIOS))
    modes.add_argument("--execute-approach", choices=tuple(SCENARIOS))
    modes.add_argument("--reset-crosswind", action="store_true")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--authorization", type=Path)
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--prior-1a")
    parser.add_argument("--prior-1b")
    parser.add_argument("--prior-2a")
    args = parser.parse_args()
    if not re.fullmatch(r"AST-(?:LIVE|CAL|SCENE)-[0-9]{8}-[0-9A-Za-z]{2,12}", args.run_id):
        parser.error("Expected an AST-LIVE, AST-CAL or AST-SCENE RUN_ID")
    if (
        args.reset_takeoff or args.reset_crosswind or args.setup_approach
    ) and not args.run_id.startswith("AST-SCENE-"):
        parser.error("Scene setup requires an AST-SCENE RUN_ID")
    if (args.calibrate or args.calibrate_crosswind) and not args.run_id.startswith("AST-CAL-"):
        parser.error("Ground calibration requires an AST-CAL RUN_ID")
    if (args.execute_1a or args.execute_1b or args.execute_approach) and not args.run_id.startswith(
        "AST-LIVE-"
    ):
        parser.error("1A requires an AST-LIVE RUN_ID")
    try:
        return asyncio.run(run(args))
    except (PermissionError, ValueError, OSError, RuntimeError) as error:
        print(json.dumps({"run_id": args.run_id, "status": "BLOCKED", "reason": str(error)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
