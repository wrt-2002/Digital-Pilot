"""Archive raw roll flight samples and audit records without overwriting evidence."""

import argparse
import gzip
import hashlib
import json
import re
from pathlib import Path

from digital_pilot.roll_flight_analysis import analyze_experiment


def archive_run(directory: Path, destination: Path, prefix: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", prefix):
        raise ValueError("Invalid archive prefix")
    destination.mkdir(parents=True, exist_ok=True)
    sample_path = directory / "samples.jsonl"
    raw = sample_path.read_bytes() if sample_path.exists() else b""
    compressed = gzip.compress(raw, mtime=0)
    archive = destination / f"{prefix}.samples.jsonl.gz"
    evidence_path = destination / f"{prefix}.evidence.json"
    if evidence_path.exists() or (archive.exists() and archive.read_bytes() != compressed):
        raise FileExistsError("Existing flight evidence must not be overwritten")
    records = {
        key: json.loads((directory / f"{key}.json").read_text(encoding="utf-8"))
        for key in ("report", "configuration", "fingerprint")
    }
    records["events"] = [
        json.loads(line)
        for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    try:
        records["analysis"] = analyze_experiment(directory)
    except (ValueError, FileNotFoundError) as exc:
        records["analysis"] = {"accepted": False, "reason": str(exc)}
    records.update(
        samples_archive=archive.name,
        samples_sha256=hashlib.sha256(raw).hexdigest(),
        archive_sha256=hashlib.sha256(compressed).hexdigest(),
    )
    archive.write_bytes(compressed)
    evidence_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    return evidence_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prefix", required=True)
    args = parser.parse_args()
    print(archive_run(args.run_directory, args.output, args.prefix))


if __name__ == "__main__":
    main()
