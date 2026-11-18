from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

import yaml

from digital_pilot.control.roll_config import HessRollManifest, RollCalibration
from digital_pilot.roll_flight_test import RollFlightExperiment, RollFlightTestConfig


def main() -> int:
    parser = argparse.ArgumentParser(description="Bounded X-Plane roll identification/validation")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--run-id", help="New unique run ID; overrides the YAML run_id")
    parser.add_argument(
        "--authorization",
        type=Path,
        required=True,
        help="UTF-8 file containing the user's explicit simulator test authorization",
    )
    parser.add_argument("--roll-manifest", type=Path)
    parser.add_argument("--roll-calibration", type=Path)
    parser.add_argument(
        "--turn-lift-gain-deg-per-g",
        type=float,
        help="Cruise turn-lift gain; use 0 to record matching telemetry without feedforward",
    )
    args = parser.parse_args()
    values = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    if args.run_id:
        values["run_id"] = args.run_id
    if args.turn_lift_gain_deg_per_g is not None:
        values["turn_lift_gain_deg_per_g"] = args.turn_lift_gain_deg_per_g
    config = RollFlightTestConfig.model_validate(values)
    manifest = HessRollManifest.load(args.roll_manifest) if args.roll_manifest else None
    calibration = None
    if args.roll_calibration:
        values = json.loads(args.roll_calibration.read_text(encoding="utf-8"))
        evidence = Path(values["evidence_path"])
        if not evidence.is_absolute():
            values["evidence_path"] = str((args.roll_calibration.parent / evidence).resolve())
        calibration = RollCalibration.model_validate(values)
    runner = RollFlightExperiment(
        Path(__file__).resolve().parents[1],
        config,
        args.authorization.read_text(encoding="utf-8"),
        manifest,
        calibration,
    )
    report = asyncio.run(runner.run())
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "COMPLETED_MEASUREMENTS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
