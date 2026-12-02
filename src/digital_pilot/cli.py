from __future__ import annotations

import argparse
import asyncio
import json
import platform
from pathlib import Path
from typing import Any

from digital_pilot.behavior_export import export_behavior
from digital_pilot.runtime import DigitalPilotRuntime
from digital_pilot.settings import EnvironmentSettings
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway, XpcConnectionError


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


async def environment_check(project_root: Path, probe_xpc: bool) -> dict[str, Any]:
    settings = EnvironmentSettings.load(project_root=project_root)
    aircraft_path = settings.c172sp_acf_path
    plugin_path = settings.xpc_plugin_path
    report: dict[str, Any] = {
        "python": platform.python_version(),
        "python_3_11": platform.python_version_tuple()[:2] == ("3", "11"),
        "project_root": str(project_root),
        "output_root": str(settings.output_root),
        "reference_root": str(settings.reference_root),
        "xplane_root": str(settings.xplane_root),
        "xpc_endpoint": f"{settings.xpc_host}:{settings.xpc_port}",
        "configs_present": (project_root / "configs").is_dir(),
        "aircraft_acf": {"path": str(aircraft_path), "exists": aircraft_path.is_file()},
        "xpc_plugin": {"path": str(plugin_path), "exists": plugin_path.is_file()},
        "phase1_write_capability": False,
        "controlled_ground_write_capability": True,
        "controlled_ground_default_enabled": False,
    }
    if probe_xpc:
        try:
            rows = await ReadOnlyXpcGateway(settings.xpc_host, settings.xpc_port).read_datarefs(
                ("sim/time/total_running_time_sec",)
            )
            report["xpc_read_probe"] = {"ok": True, "value": rows[0][0]}
        except XpcConnectionError as exc:
            report["xpc_read_probe"] = {"ok": False, "error": str(exc)}
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="digital-pilot")
    sub = parser.add_subparsers(dest="command", required=True)
    env = sub.add_parser("env-check", help="Inspect the local Phase-1 environment")
    env.add_argument("--probe-xpc", action="store_true", help="Perform one GETD read probe")
    export = sub.add_parser("export-behavior", help="Regenerate behavior tables from raw events")
    export.add_argument("--capture", type=Path, required=True)
    run = sub.add_parser("run-shadow", help="Run the Phase-1 shadow pipeline")
    run.add_argument("--source", choices=("fixture", "xpc"), default="fixture")
    run.add_argument("--output", type=Path, default=Path("output/runs"))
    run.add_argument("--xpc-host")
    run.add_argument("--xpc-port", type=int)
    run.add_argument("--pilot-profile", default="reference_standard_pilot")
    run.add_argument("--pilot-profile-version", default="1.0.0")
    run.add_argument("--seed", type=int)
    run.add_argument("--duration-s", type=float)
    run.add_argument("--sample-hz", type=float, default=10.0)
    run.add_argument("--vision-timing", choices=("legacy", "fixed", "emma"), default="legacy")
    run.add_argument("--vision-initial-fixation", help="Initial cockpit object ID for timed vision")
    run.add_argument(
        "--control-model",
        choices=("legacy", "cascaded_pid", "hess", "shadow_compare"),
        default="cascaded_pid",
    )
    run.add_argument("--hess-pitch-gain-ratio-per-n", type=float)
    run.add_argument("--hess-pitch-sign", type=float, choices=(-1.0, 1.0))
    return parser


async def async_main(args: argparse.Namespace) -> int:
    root = _project_root()
    if args.command == "env-check":
        print(
            json.dumps(await environment_check(root, args.probe_xpc), indent=2, ensure_ascii=False)
        )
        return 0
    if args.command == "export-behavior":
        result = export_behavior(args.capture)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    runtime = DigitalPilotRuntime(
        root,
        (root / args.output).resolve() if not args.output.is_absolute() else args.output,
        args.source,
        args.xpc_host,
        args.xpc_port,
        args.pilot_profile,
        args.pilot_profile_version,
        args.seed,
        args.duration_s,
        args.sample_hz,
        args.control_model,
        None,
        args.hess_pitch_gain_ratio_per_n,
        args.hess_pitch_sign,
        vision_timing=args.vision_timing,
        vision_initial_fixation=args.vision_initial_fixation,
    )
    try:
        manifest, workload, summary_path = await runtime.run()
    except asyncio.CancelledError:
        runtime.emergency_stop("operator interrupt")
        raise
    print(
        json.dumps(
            {
                "run_id": manifest.run_id,
                "mode": manifest.run_mode,
                "overall_workload": workload.overall_workload,
                "summary": str(summary_path),
                "simulator_writes": 0,
            },
            indent=2,
        )
    )
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(async_main(build_parser().parse_args())))


if __name__ == "__main__":
    main()
