import argparse
import json
from pathlib import Path

from digital_pilot.roll_flight_analysis import analyze_experiment


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_directory", type=Path)
    args = parser.parse_args()
    result = analyze_experiment(args.run_directory)
    path = args.run_directory / "analysis.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {k: v for k, v in result.items() if k != "configuration"}, ensure_ascii=False, indent=2
        )
    )
    return 0 if result["accepted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
