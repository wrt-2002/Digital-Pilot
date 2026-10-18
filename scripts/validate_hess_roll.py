"""Reproducible offline tests and read-only XPC capture; no simulator write API."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from digital_pilot.control.lateral_state import number, on_ground
from digital_pilot.control.roll_config import HessRollManifest
from digital_pilot.control.roll_validation import identify_roll_response, run_offline_roll_case
from digital_pilot.provenance import sha256_file
from digital_pilot.settings import get_settings
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway
from digital_pilot.types import AircraftStateSnapshot

ROOT = Path(__file__).resolve().parents[1]


async def capture(args: argparse.Namespace) -> dict[str, Any]:
    root = ROOT / "configs/aircraft/xplane11.laminar.c172sp.steam"
    package = AircraftPackage.load(root).with_state_extension(root / "lateral_state.yaml")
    adapter = AircraftAdapter(package, ReadOnlyXpcGateway(
        host=args.host, port=args.port, timeout_s=1,
    ))
    samples = []
    deadline = time.monotonic() + args.duration_s
    while time.monotonic() < deadline:
        start = time.monotonic()
        snapshot = await adapter.read_snapshot()
        for signal in ("rates.roll_deg_s", "rates.pitch_deg_s", "rates.yaw_deg_s",
                       "aero.sideslip_deg", "navigation.track_true_deg",
                       "navigation.heading_true_deg", "attitude.roll_deg"):
            number(snapshot, signal)
        samples.append(snapshot.model_dump(mode="json"))
        await asyncio.sleep(max(0, .1 - (time.monotonic() - start)))
    settings = get_settings()
    acf = (args.xplane_root / "Aircraft/Laminar Research/Cessna 172SP/Cessna_172SP.acf"
           if args.xplane_root else settings.c172sp_acf_path)
    return {"source": "xplane_read_only", "network_write_packets": 0,
            "aircraft_package_hash": package.content_hash,
            "aircraft_file_sha256": sha256_file(acf), "samples": samples,
            "limitation": "Read-only capture confirms states, not closed-loop roll control."}


def identify(path: Path) -> dict[str, Any]:
    recording = json.loads(path.read_text(encoding="utf-8"))
    if recording.get("source") != "xplane_read_only":
        raise ValueError("Identification requires a labelled X-Plane read-only recording")
    rows: list[dict[str, float]] = []
    identities = set()
    speeds = []
    for item in recording["samples"]:
        snapshot = AircraftStateSnapshot.model_validate(item)
        identities.add((snapshot.aircraft_id, snapshot.aircraft_identity_token))
        speed = number(snapshot, "airspeed.true_kt")
        if (on_ground(snapshot) or number(snapshot, "altitude.agl_ft") < 300
                or not 55 <= speed <= 130
                or abs(number(snapshot, "aero.sideslip_deg")) > 5
                or abs(number(snapshot, "attitude.roll_deg")) > 20
                or snapshot.signals.get("simulator.paused") is not False
                or snapshot.signals.get("automation.autopilot_engaged") is not False):
            raise ValueError("Identification requires airborne, unpaused, manual, small-bank data")
        speeds.append(speed)
        rows.append({"time_s": number(snapshot, "simulator.time_s"),
                     "roll_rate_deg_s": number(snapshot, "rates.roll_deg_s"),
                     "roll_input": number(snapshot, "pilot_input.roll")})
    if len(identities) != 1 or (speeds and max(speeds) - min(speeds) > 10):
        raise ValueError("Identification requires one aircraft at a nearly constant airspeed")
    fit = identify_roll_response(rows)
    return {**fit, "recording_path": str(path.resolve()),
            "recording_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "aircraft_package_hash": recording["aircraft_package_hash"],
            "aircraft_file_sha256": recording["aircraft_file_sha256"],
            "minimum_recorded_tas_kt": min(speeds), "maximum_recorded_tas_kt": max(speeds)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "read-only", "identify"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--manifest", type=Path,
                        default=ROOT / "configs/control_models/hess_roll/manifest.yaml")
    parser.add_argument("--duration-s", type=float, default=10)
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--xplane-root", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output path to preserve existing evidence")
    if args.mode == "read-only":
        if not 0 < args.duration_s <= 600:
            parser.error("Capture duration must be in (0, 600] seconds")
        report = asyncio.run(capture(args))
    elif args.mode == "identify":
        if args.input is None:
            parser.error("--input is required for identification")
        report = identify(args.input)
    else:
        values = HessRollManifest.load(args.manifest).model_dump(mode="python")
        assumed_mapping = values["mapping"]["gain_ratio_per_n"] is None
        if assumed_mapping:
            values["mapping"] = {"gain_ratio_per_n": .1, "sign": 1}
        cases = []
        for composition in ("legacy", "blend", "direct"):
            values["execution"]["composition"] = composition
            manifest = HessRollManifest.model_validate(values)
            for speed, dt in ((70., .1), (90., .05), (90., .1), (110., .2)):
                cases.append(run_offline_roll_case(manifest, speed_kt=speed, sample_period_s=dt))
        report = {"source": "synthetic_offline_only", "network_write_packets": 0,
                  "assumed_mapping": assumed_mapping, "cases": cases,
                  "passed": all(case["passed"] for case in cases)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {k: v for k, v in report.items() if k not in {"samples", "cases"}}
    summary.update(output=str(args.output.resolve()))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if report.get("passed") is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
