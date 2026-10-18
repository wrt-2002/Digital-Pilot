"""Recompute metrics from checked-in compressed flight evidence, without X-Plane."""

import argparse
import gzip
import hashlib
import json
import tempfile
from pathlib import Path

from digital_pilot.roll_flight_analysis import analyze_experiment


def replay(evidence_path: Path) -> dict:
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    archive = evidence_path.parent / evidence["samples_archive"]
    compressed = archive.read_bytes()
    if hashlib.sha256(compressed).hexdigest() != evidence["archive_sha256"]:
        raise ValueError("Compressed evidence hash mismatch")
    samples = gzip.decompress(compressed)
    if hashlib.sha256(samples).hexdigest() != evidence["samples_sha256"]:
        raise ValueError("Raw evidence hash mismatch")
    with tempfile.TemporaryDirectory(prefix="hess-roll-replay-") as temporary:
        directory = Path(temporary)
        (directory / "samples.jsonl").write_bytes(samples)
        for key in ("report", "configuration"):
            (directory / f"{key}.json").write_text(json.dumps(evidence[key]), encoding="utf-8")
        return analyze_experiment(directory)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    result = replay(args.evidence)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["accepted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
