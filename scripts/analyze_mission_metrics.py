from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from digital_pilot.full_mission import FullMissionConfig
from digital_pilot.mission_metrics import write_mission_metrics

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml"
RUNS = ROOT / "test-results/runs"


def _mission_status(run: Path) -> str | None:
    path = run / "reports/final_report.json"
    if not path.is_file():
        return None
    value: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        return None
    status = value.get("status")
    return status if isinstance(status, str) else None


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(
        description="Generate tracking and control-quality metrics from a mission audit"
    )
    value.add_argument("--run-id", required=True)
    value.add_argument("--stage", choices=("G12", "G13", "G14"), required=True)
    value.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    return value


def main() -> int:
    args = parser().parse_args()
    run = RUNS / args.run_id
    audit = run / f"evidence/telemetry/{args.stage}/mission_audit.jsonl"
    if not audit.is_file():
        raise FileNotFoundError(f"Mission audit not found: {audit}")
    report = write_mission_metrics(
        audit,
        FullMissionConfig.load(args.config),
        run / "reports",
        mission_status=_mission_status(run),
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["control_samples"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
