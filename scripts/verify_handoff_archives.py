from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_stream(stream: Any) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def verify(directory: Path) -> dict[str, Any]:
    manifest = json.loads((directory / "handoff-manifest.json").read_text(encoding="utf-8"))
    results: dict[str, Any] = {"archives": {}, "ok": True}
    inventory_keys = {
        "core": ("core_files", "digital-pilot/"),
        "evidence": ("evidence_files", "digital-pilot-evidence/"),
    }
    for archive_name, expected_archive in manifest["archives"].items():
        archive_path = directory / archive_name
        kind = "evidence" if "evidence" in archive_name else "core"
        inventory_name, prefix = inventory_keys[kind]
        expected_files = {
            prefix + item["path"]: item for item in manifest[inventory_name]
        }
        archive_result: dict[str, Any] = {
            "sha256_ok": sha256_file(archive_path) == expected_archive["sha256"],
            "size_ok": archive_path.stat().st_size == expected_archive["size"],
            "files_checked": 0,
            "errors": [],
        }
        with zipfile.ZipFile(archive_path) as archive:
            actual_names = {item.filename for item in archive.infolist() if not item.is_dir()}
            missing = sorted(set(expected_files) - actual_names)
            unexpected = sorted(actual_names - set(expected_files))
            if missing:
                archive_result["errors"].append({"missing": missing})
            if unexpected:
                archive_result["errors"].append({"unexpected": unexpected})
            for name, expected_file in expected_files.items():
                if name not in actual_names:
                    continue
                with archive.open(name) as stream:
                    digest = sha256_stream(stream)
                if digest != expected_file["sha256"]:
                    archive_result["errors"].append({"hash_mismatch": name})
                archive_result["files_checked"] += 1
        archive_result["ok"] = bool(
            archive_result["sha256_ok"]
            and archive_result["size_ok"]
            and not archive_result["errors"]
        )
        results["archives"][archive_name] = archive_result
        results["ok"] = results["ok"] and archive_result["ok"]
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify handoff ZIP and per-file SHA-256")
    parser.add_argument("directory", type=Path, nargs="?", default=Path.cwd())
    args = parser.parse_args()
    result = verify(args.directory.resolve())
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
