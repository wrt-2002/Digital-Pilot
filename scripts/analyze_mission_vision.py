from __future__ import annotations

import argparse
import json
from pathlib import Path

from digital_pilot.perception.mission_vision import example_frames
from digital_pilot.perception.mission_vision_analysis import analyze_mission_vision

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_VISION = ROOT / "configs/aircraft/xplane11.laminar.c172sp.steam/vision_timing.yaml"


def main() -> int:
    parser = argparse.ArgumentParser(description="Pair fixed-delay and EMMA mission vision replays")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--capture", type=Path, help="Directory containing frames.jsonl and capture.json"
    )
    source.add_argument(
        "--example", action="store_true", help="Use the continuous engineering fixture"
    )
    parser.add_argument("--vision-config", type=Path, default=DEFAULT_VISION)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.example:
        args.output.mkdir(parents=True, exist_ok=True)
        frames_path = args.output / "example_frames.jsonl"
        with frames_path.open("w", encoding="utf-8") as stream:
            for frame in example_frames():
                stream.write(frame.model_dump_json() + "\n")
        capture = {"source": "synthetic", "run_id": "continuous-engineering-fixture"}
    else:
        frames_path = args.capture / "frames.jsonl"
        capture = json.loads((args.capture / "capture.json").read_text(encoding="utf-8"))
    summary = analyze_mission_vision(frames_path, args.vision_config, args.output, capture=capture)
    print(
        json.dumps(
            {
                "status": summary["status"],
                "issues": summary["issues"],
                "frame_count": summary["frame_count"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
