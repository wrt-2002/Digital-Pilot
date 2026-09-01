from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from digital_pilot.settings import EnvironmentSettings

STAMP = "20260901"
CORE_NAME = f"digital-pilot-handoff-{STAMP}-core.zip"
EVIDENCE_NAME = f"digital-pilot-handoff-{STAMP}-evidence.zip"
def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inventory(root: Path) -> list[dict[str, Any]]:
    return [
        {
            "path": path.relative_to(root).as_posix(),
            "size": path.stat().st_size,
            "sha256": sha256(path),
        }
        for path in sorted(root.rglob("*"))
        if path.is_file()
    ]


def copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def _remove_readonly(function: Any, path: str, _: Any) -> None:
    os.chmod(path, 0o700)
    function(path)


def copy_tree_filtered(source: Path, destination: Path) -> None:
    excluded_names = {
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "htmlcov",
    }
    excluded_suffixes = {".pyc", ".pyo"}
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if any(part in excluded_names for part in relative.parts):
            continue
        if path.is_file() and path.suffix.lower() not in excluded_suffixes:
            copy_file(path, destination / relative)


def tracked_files(root: Path) -> Iterable[Path]:
    output = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True
    ).stdout
    for item in output.split(b"\0"):
        if item:
            yield root / os.fsdecode(item)


def zip_directory(source: Path, target: Path) -> None:
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(source).as_posix())


def selected_reports(root: Path, destination: Path) -> None:
    run_ids = (
        "20260829-185729",
        "20260825-192526",
        "20260829-185640",
        "20260829-201835",
        "20260829-204925",
    )
    for run_id in run_ids:
        report_root = root / "test-results" / "runs" / run_id / "reports"
        if report_root.is_dir():
            copy_tree_filtered(report_root, destination / run_id / "reports")
        session = root / "test-results" / "runs" / run_id / "session.json"
        if session.is_file():
            copy_file(session, destination / run_id / "session.json")


def build(
    root: Path,
    destination: Path,
    *,
    paper_source: Path | None = None,
    manual_source: Path | None = None,
) -> tuple[Path, Path, Path]:
    root = root.resolve()
    destination = destination.resolve()
    build_root = destination / "handoff-build"
    if build_root.exists():
        if build_root.parent != destination or build_root.name != "handoff-build":
            raise RuntimeError("Refusing to clear an unexpected build path")
        shutil.rmtree(build_root, onerror=_remove_readonly)
    core_stage = build_root / "core" / "digital-pilot"
    evidence_stage = build_root / "evidence" / "digital-pilot-evidence"
    core_stage.mkdir(parents=True)
    evidence_stage.mkdir(parents=True)

    for source in tracked_files(root):
        copy_file(source, core_stage / source.relative_to(root))
    copy_tree_filtered(root / ".git", core_stage / ".git")
    copy_tree_filtered(root / "wheelhouse", core_stage / "wheelhouse")
    selected_reports(root, core_stage / "selected-test-reports")

    copy_tree_filtered(root / "test-results", evidence_stage / "test-results")
    for qa in sorted(root.glob("_qa*")):
        if qa.is_dir():
            copy_tree_filtered(qa, evidence_stage / "qa" / qa.name)
    if (root / "output").is_dir():
        copy_tree_filtered(root / "output", evidence_stage / "output")
    qn_actr = root / "tmp" / "qn-actr-release"
    if not qn_actr.is_dir() or not (qn_actr / "LICENSE").is_file():
        raise FileNotFoundError("QN-ACTR source or LGPL license is missing")
    copy_tree_filtered(qn_actr, evidence_stage / "references" / "QN-ACTR-Release")

    settings = EnvironmentSettings.load(project_root=root)
    paper = paper_source or settings.reference_root / (
        "papers/Cognitive Modeling of Pilot Performance.pdf"
    )
    manual = manual_source or settings.xplane_root / (
        "Aircraft/Laminar Research/Cessna 172SP/X-Plane_C172_Pilot_Operating_Manual.pdf"
    )
    for source, relative in (
        (paper, Path("references/papers/Cognitive Modeling of Pilot Performance.pdf")),
        (manual, Path("references/manuals/X-Plane_C172_Pilot_Operating_Manual.pdf")),
    ):
        if not source.is_file():
            raise FileNotFoundError(f"Required reference is missing: {source}")
        copy_file(source, evidence_stage / relative)

    destination.mkdir(parents=True, exist_ok=True)
    core_zip = destination / CORE_NAME
    evidence_zip = destination / EVIDENCE_NAME
    zip_directory(build_root / "core", core_zip)
    zip_directory(build_root / "evidence", evidence_zip)

    external = {
        "xplane_executable": settings.xplane_root / "X-Plane.exe",
        "xpc_plugin": settings.xpc_plugin_path,
        "c172sp_acf": settings.c172sp_acf_path,
        "navdata": settings.xplane_navdata_path,
    }
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "project": "digital-pilot",
        "handoff_tag": f"handoff-{STAMP}",
        "python": {"version": sys.version.split()[0], "architecture": "x64"},
        "configuration_precedence": ["CLI", "environment", "portable_default"],
        "xpc": {"transport": "UDP", "default_host": "127.0.0.1", "default_port": 49009},
        "archives": {
            CORE_NAME: {"size": core_zip.stat().st_size, "sha256": sha256(core_zip)},
            EVIDENCE_NAME: {
                "size": evidence_zip.stat().st_size,
                "sha256": sha256(evidence_zip),
            },
        },
        "core_files": inventory(core_stage),
        "evidence_files": inventory(evidence_stage),
        "external_components_not_packaged": {
            key: {
                "recorded_path": str(path),
                "exists": path.is_file(),
                "size": path.stat().st_size if path.is_file() else None,
                "sha256": sha256(path) if path.is_file() else None,
            }
            for key, path in external.items()
        },
        "safety_statement": (
            "Packaging ran offline and invoked no simulator write path. A new RUN_ID and fresh "
            "fingerprints are mandatory before the target device's first controlled write."
        ),
    }
    manifest_path = destination / "handoff-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    sums = destination / "SHA256SUMS.txt"
    sums.write_text(
        "".join(
            f"{manifest['archives'][name]['sha256']}  {name}\n"
            for name in (CORE_NAME, EVIDENCE_NAME)
        ),
        encoding="utf-8",
    )
    return core_zip, evidence_zip, manifest_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the two-device handoff archives")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--paper", type=Path)
    parser.add_argument("--manual", type=Path)
    args = parser.parse_args()
    destination = args.destination or args.root
    outputs = build(
        args.root,
        destination,
        paper_source=args.paper,
        manual_source=args.manual,
    )
    print(json.dumps({"outputs": [str(path) for path in outputs]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
