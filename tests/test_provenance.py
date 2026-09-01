from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from digital_pilot.provenance import (
    FileFingerprint,
    GitSnapshot,
    SceneBaseline,
    SessionFingerprint,
    _git_snapshot,
    capture_session_fingerprint,
    dependency_snapshot,
    sha256_file,
    sha256_tree,
)


def _scene() -> SceneBaseline:
    return SceneBaseline(
        aircraft_id="c172",
        simulator_desktop_only=True,
        aircraft_cold_or_checkpoint_static=True,
        safe_parking_location=True,
        parking_brake_set=True,
        no_surrounding_traffic=True,
        no_control_conflict=True,
        emergency_stop_ready=True,
        multiplayer_disabled=True,
    )


def _fingerprint(source: str = "source") -> SessionFingerprint:
    missing = FileFingerprint(path="missing", exists=False, sha256=None)
    return SessionFingerprint(
        run_id="run",
        captured_at=datetime.now(UTC),
        project_root="root",
        git=GitSnapshot(available=False, worktree_summary="unavailable"),
        python_version="3.11",
        dependencies=("a==1",),
        source_sha256=source,
        configs_sha256="configs",
        sop_sha256="sop",
        rules_sha256="rules",
        control_sha256="control",
        safety_sha256="safety",
        xplane=missing,
        xpc_plugin=missing,
        aircraft_acf=missing,
        aircraft_id="c172",
        aircraft_package_version="1.0",
        test_mode="strict",
        random_seed=172,
        scene=_scene(),
    )


def test_tree_and_file_hash_are_stable_and_exclude_generated_paths(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a", encoding="utf-8")
    first = sha256_tree(tmp_path, frozenset({".py"}))
    (tmp_path / "test-results").mkdir()
    (tmp_path / "test-results" / "ignored.py").write_text("ignored", encoding="utf-8")
    assert sha256_tree(tmp_path, frozenset({".py"})) == first
    assert sha256_file(tmp_path / "src" / "a.py") is not None
    assert sha256_file(tmp_path / "missing") is None


def test_session_compatibility_ignores_capture_time_and_scene_but_not_source() -> None:
    baseline = _fingerprint()
    current = baseline.model_copy(
        update={
            "captured_at": datetime.now(UTC),
            "scene": _scene().model_copy(update={"weather": "changed"}),
        }
    )
    baseline.assert_compatible(current)
    with pytest.raises(ValueError, match="new RUN_ID"):
        baseline.assert_compatible(_fingerprint("changed"))


def test_authorization_timestamp_and_file_fingerprint(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_text("content", encoding="utf-8")
    captured = FileFingerprint.capture(path)
    assert captured.exists and captured.sha256 == sha256_file(path)
    from digital_pilot.provenance import GroundWriteAuthorization

    with pytest.raises(ValueError, match="timezone"):
        GroundWriteAuthorization(
            run_id="run",
            exact_text="bad",
            received_at=datetime.now(),
            allowed_stages=("G9",),
            aircraft_id="c172",
            scene=_scene(),
        )


def test_ground_authorization_accepts_recorded_standing_instruction() -> None:
    from digital_pilot.provenance import GroundWriteAuthorization

    authorization = GroundWriteAuthorization(
        run_id="run",
        basis="standing_instruction",
        standing_instruction="operator delegated future isolated simulator tests",
        received_at=datetime.now(UTC),
        allowed_stages=("G9", "G10", "G11"),
        aircraft_id="c172",
        scene=_scene(),
    )
    assert authorization.valid


def test_dependency_git_and_full_capture_are_explicit(tmp_path: Path) -> None:
    assert any(item.startswith("digital-pilot==") for item in dependency_snapshot())
    git = _git_snapshot(tmp_path)
    assert not git.available and "unavailable" in git.worktree_summary
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "module.py").write_text("value = 1", encoding="utf-8")
    captured = capture_session_fingerprint(tmp_path, "run", _scene())
    assert captured.run_id == "run"
    assert captured.source_sha256
