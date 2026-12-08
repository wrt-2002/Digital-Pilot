"""Streamlined AST four-axis runner for local X-Plane 11 desktop simulation."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from digital_pilot.ast_approach import (
    SCENARIOS,
    ApproachId,
    prepare_approach,
    run_approach,
)
from digital_pilot.ast_live import (
    OBSERVATIONS,
    AstAuthorization,
    AstExercise,
    AstOperation,
    load_controller,
    load_mission,
    release_snapshot,
    runway_position,
)
from digital_pilot.ast_presim import ABLATION_MODELS, build_benchmark_controller
from digital_pilot.control.c172_ias import C172_STEAM_ID
from digital_pilot.flight_control import ControlledFlightXpcGateway, FlightControlAuthorityManager
from digital_pilot.provenance import FlightSceneBaseline
from digital_pilot.settings import get_settings
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "test-results/runs"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def json_write(path: Path, document: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )


def git_head_or_unknown() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        return "unknown"


def auto_run_id(operation: AstOperation) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    prefix = (
        "AST-SCENE"
        if operation.startswith("reset")
        else ("AST-CAL" if operation == "calibration" else "AST-LIVE")
    )
    return f"{prefix}-{stamp}"


def build_local_authorization(run_id: str, operation: AstOperation) -> AstAuthorization:
    """Create a local desktop simulator authorization without manual arming ceremony."""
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
        emergency_stop_method="X-Plane pause key or Ctrl+C",
    )
    authorization = AstAuthorization(
        run_id=run_id,
        operation=operation,
        basis="standing_instruction",
        received_at=datetime.now(UTC),
        aircraft_id=C172_STEAM_ID,
        scene=scene,
    )
    return authorization.model_copy(update={"standing_instruction": authorization.expected_text})


def resolve_operation(args: argparse.Namespace) -> tuple[AstOperation, ApproachId | None]:
    approach_name = cast("ApproachId | None", args.setup_approach or args.execute_approach)
    if args.setup_approach:
        return cast("AstOperation", f"reset_{args.setup_approach}"), approach_name
    if args.execute_approach:
        return cast("AstOperation", args.execute_approach), approach_name
    if args.reset_crosswind:
        return "reset_1B", None
    if args.reset_takeoff:
        return "reset", None
    if args.calibrate or args.calibrate_crosswind:
        return "calibration", None
    if args.execute_1b:
        return "1B", None
    return "1A", None


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    if settings.xpc_host != "127.0.0.1" or settings.xpc_port != 49009:
        raise PermissionError("AST only allows the local XPlaneConnect endpoint (127.0.0.1:49009)")

    root = ROOT / "configs/aircraft" / C172_STEAM_ID
    package = AircraftPackage.load(root).with_state_extension(root / "lateral_state.yaml")
    reader = ReadOnlyXpcGateway(timeout_s=0.20, connection_attempts=1)
    adapter = AircraftAdapter(package, reader, observation_datarefs=OBSERVATIONS)
    mission, config = load_mission(ROOT), load_controller(ROOT)
    benchmark = (
        build_benchmark_controller(ROOT, args.model, mission=mission, runway=mission.runway)
        if args.benchmark_profile
        else None
    )
    provenance = {
        "model_id": args.model,
        "controller_profile": "phase5_benchmark" if benchmark else "legacy_desktop",
        "controller_sha256": benchmark.configuration_hash
        if benchmark
        else config.configuration_hash,
    }
    initial = await adapter.read_snapshot()
    start_state = await release_snapshot(reader)

    if args.preflight:
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "simulator_writes": 0,
                    "git_commit_sha": git_head_or_unknown(),
                    **provenance,
                    "runway_along_cross_m": runway_position(mission, initial),
                    "observed": start_state,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0

    operation, approach_name = resolve_operation(args)
    scenario = SCENARIOS[approach_name] if approach_name is not None else None
    run_id: str = args.run_id or auto_run_id(operation)
    authorization = build_local_authorization(run_id, operation)

    run_dir = RUNS / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    json_write(
        run_dir / "session.json",
        {
            "run_id": run_id,
            "operation": operation,
            "git_commit_sha": git_head_or_unknown(),
            **provenance,
            "started_at_utc": authorization.received_at.isoformat(),
            "initial_snapshot": initial.model_dump(mode="json"),
        },
    )

    audit_path = run_dir / "flight.jsonl"
    with audit_path.open("w", encoding="utf-8", newline="\n") as stream:

        def audit(event: dict[str, Any]) -> None:
            stream.write(
                json.dumps({**event, "model_id": args.model}, allow_nan=False, ensure_ascii=False)
                + "\n"
            )
            stream.flush()

        authority = FlightControlAuthorityManager()
        gateway = ControlledFlightXpcGateway(authority.manager_id, timeout_s=0.20)
        exercise = AstExercise(
            mission,
            config,
            authority,
            gateway,
            reader,
            adapter.read_snapshot,
            audit,
            run_id,
            benchmark=benchmark,
        )
        exercise.latest_snapshot = initial
        audit({"event": "started", "run_id": run_id, "operation": operation, **provenance})
        authority.request_lease(authorization, "G12", ttl_s=600, max_writes=4000)
        report: dict[str, Any] = {
            **provenance,
            "run_id": run_id,
            "operation": operation,
            "status": "FAIL",
        }
        try:
            if args.setup_approach and scenario is not None:
                report["measurements"] = await prepare_approach(
                    exercise, scenario, check_weather=args.strict_weather
                )
            elif args.execute_approach and scenario is not None:
                if args.auto_reset:
                    await prepare_approach(exercise, scenario, check_weather=args.strict_weather)
                report["measurements"] = await run_approach(
                    exercise, authorization, scenario, check_weather=args.strict_weather
                )
            elif args.reset_takeoff or args.reset_crosswind:
                report["measurements"] = await exercise.reset_takeoff(
                    crosswind=args.reset_crosswind
                )
            elif args.calibrate or args.calibrate_crosswind:
                report["measurements"] = await exercise.calibrate(
                    crosswind=args.calibrate_crosswind
                )
            else:
                if args.auto_reset:
                    await exercise.reset_takeoff(crosswind=bool(args.execute_1b))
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
    json_write(run_dir / "report.json", report)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 1


class SelectBenchmark(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        namespace.model = values
        namespace.benchmark_profile = True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.set_defaults(benchmark_profile=False)
    parser.add_argument(
        "--model",
        choices=ABLATION_MODELS,
        action=SelectBenchmark,
        default="M3_DM_4Axis_Skilled",
        help="Select the matched offline benchmark profile (omission preserves desktop tuning)",
    )
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--preflight", action="store_true", help="Read-only XPC connection check")
    modes.add_argument("--execute-1a", action="store_true", help="Run 1A calm takeoff")
    modes.add_argument("--execute-1b", action="store_true", help="Run 1B crosswind takeoff")
    modes.add_argument(
        "--execute-approach",
        choices=tuple(SCENARIOS),
        help="Run approach scenario (2A, 2B, or 2B_LANDING)",
    )
    modes.add_argument("--reset-takeoff", action="store_true", help="Reset to runway takeoff")
    modes.add_argument(
        "--reset-crosswind", action="store_true", help="Reset to crosswind runway takeoff"
    )
    modes.add_argument(
        "--setup-approach", choices=tuple(SCENARIOS), help="Position aircraft at approach start"
    )
    modes.add_argument("--calibrate", action="store_true", help="Optional ground surface check")
    modes.add_argument(
        "--calibrate-crosswind", action="store_true", help="Optional crosswind ground check"
    )
    parser.add_argument(
        "--auto-reset",
        action="store_true",
        help="Automatically reset/position aircraft immediately before executing the flight",
    )
    parser.add_argument(
        "--strict-weather",
        action="store_true",
        help="Fail if X-Plane native weather does not exactly match the scenario preset",
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="Optional run identifier (auto-generated from UTC timestamp if omitted)",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return asyncio.run(run(args))
    except (PermissionError, ValueError, OSError, RuntimeError) as error:
        print(
            json.dumps(
                {"run_id": args.run_id, "status": "ERROR", "reason": str(error)},
                ensure_ascii=False,
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
