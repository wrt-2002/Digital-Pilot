from __future__ import annotations

import hashlib
import json
import platform
import subprocess
from datetime import UTC, datetime
from importlib.metadata import distributions
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator

from digital_pilot.settings import get_settings
from digital_pilot.types import FrozenModel

EXCLUDED_TREE_PARTS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "output",
        "test-results",
        "tmp",
    }
)


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_tree(root: Path, suffixes: frozenset[str] | None = None) -> str:
    digest = hashlib.sha256()
    if not root.is_dir():
        return digest.hexdigest()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root)
        if any(part in EXCLUDED_TREE_PARTS or part.startswith("_qa_") for part in relative.parts):
            continue
        if suffixes is not None and path.suffix.lower() not in suffixes:
            continue
        digest.update(relative.as_posix().encode("utf-8"))
        digest.update(b"\x00")
        digest.update(path.read_bytes())
        digest.update(b"\x00")
    return digest.hexdigest()


def dependency_snapshot() -> tuple[str, ...]:
    return tuple(
        sorted(
            f"{distribution.metadata['Name']}=={distribution.version}"
            for distribution in distributions()
            if distribution.metadata["Name"]
        )
    )


class FileFingerprint(FrozenModel):
    path: str
    exists: bool
    sha256: str | None

    @classmethod
    def capture(cls, path: Path) -> FileFingerprint:
        resolved = path.resolve()
        return cls(path=str(resolved), exists=resolved.is_file(), sha256=sha256_file(resolved))


class GitSnapshot(FrozenModel):
    available: bool
    commit: str | None = None
    worktree_summary: str


class SceneBaseline(FrozenModel):
    simulator_desktop_only: bool = False
    aircraft_id: str
    aircraft_cold_or_checkpoint_static: bool = False
    safe_parking_location: bool = False
    parking_brake_set: bool = False
    no_surrounding_traffic: bool = False
    no_control_conflict: bool = False
    emergency_stop_ready: bool = False
    multiplayer_disabled: bool = False
    weather: str = "unrecorded"
    payload: str = "unrecorded"

    @property
    def all_confirmed(self) -> bool:
        return all(
            (
                self.simulator_desktop_only,
                self.aircraft_cold_or_checkpoint_static,
                self.safe_parking_location,
                self.parking_brake_set,
                self.no_surrounding_traffic,
                self.no_control_conflict,
                self.emergency_stop_ready,
                self.multiplayer_disabled,
            )
        )


class GroundWriteAuthorization(FrozenModel):
    run_id: str
    basis: Literal["explicit_current_message", "standing_instruction"] = "explicit_current_message"
    exact_text: str | None = None
    standing_instruction: str | None = None
    received_at: datetime
    allowed_stages: tuple[Literal["G9", "G10", "G11"], ...]
    aircraft_id: str
    scene: SceneBaseline
    operator: str = "project_operator"

    @property
    def expected_text(self) -> str:
        return f"我授权 RUN_ID={self.run_id} 在 X-Plane 11 隔离场景执行 G9-G11 写入测试"

    @property
    def valid(self) -> bool:
        explicit = (
            self.basis == "explicit_current_message" and self.exact_text == self.expected_text
        )
        standing = self.basis == "standing_instruction" and bool(self.standing_instruction)
        return (
            (explicit or standing)
            and self.scene.aircraft_id == self.aircraft_id
            and self.scene.all_confirmed
            and self.allowed_stages == ("G9", "G10", "G11")
        )

    @field_validator("received_at")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("Authorization timestamp must include a timezone")
        return value


class FlightSceneBaseline(FrozenModel):
    """Reviewed simulator-only scene bound to a flight-test authorization."""

    simulator_desktop_only: bool = False
    aircraft_id: str
    airport_icao: str
    runway_id: str
    checkpoint_id: str
    scenario_id: str
    scenario_version: str
    weather_profile_id: str
    payload_profile_id: str
    center_of_gravity_profile_id: str
    failure_profile_id: str
    multiplayer_disabled: bool = False
    external_systems_disconnected: bool = False
    no_control_conflict: bool = False
    emergency_stop_ready: bool = False
    operator_monitoring: bool = False
    emergency_stop_method: str

    @property
    def all_confirmed(self) -> bool:
        identifiers = (
            self.aircraft_id,
            self.airport_icao,
            self.runway_id,
            self.checkpoint_id,
            self.scenario_id,
            self.scenario_version,
            self.weather_profile_id,
            self.payload_profile_id,
            self.center_of_gravity_profile_id,
            self.failure_profile_id,
            self.emergency_stop_method,
        )
        return all(identifiers) and all(
            (
                self.simulator_desktop_only,
                self.multiplayer_disabled,
                self.external_systems_disconnected,
                self.no_control_conflict,
                self.emergency_stop_ready,
                self.operator_monitoring,
            )
        )

    @property
    def immutable_digest(self) -> str:
        encoded = json.dumps(
            self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


class FlightWriteAuthorization(FrozenModel):
    run_id: str
    basis: Literal["explicit_current_message", "standing_instruction"]
    received_at: datetime
    allowed_stages: tuple[Literal["G12", "G13", "G14"], ...]
    aircraft_id: str
    scene: FlightSceneBaseline
    exact_text: str | None = None
    standing_instruction: str | None = None
    operator: str = "project_operator"

    @property
    def expected_text(self) -> str:
        return f"我授权 RUN_ID={self.run_id} 在 X-Plane 11 隔离场景执行 G12-G14 飞行写入测试"

    @property
    def valid(self) -> bool:
        explicit = (
            self.basis == "explicit_current_message" and self.exact_text == self.expected_text
        )
        standing = self.basis == "standing_instruction" and bool(self.standing_instruction)
        return (
            (explicit or standing)
            and self.scene.aircraft_id == self.aircraft_id
            and self.scene.all_confirmed
            and self.allowed_stages == ("G12", "G13", "G14")
        )

    @field_validator("received_at")
    @classmethod
    def flight_timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("Flight authorization timestamp must include a timezone")
        return value


class SessionFingerprint(FrozenModel):
    run_id: str
    captured_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    project_root: str
    git: GitSnapshot
    python_version: str
    dependencies: tuple[str, ...]
    source_sha256: str
    configs_sha256: str
    sop_sha256: str
    rules_sha256: str
    control_sha256: str
    safety_sha256: str
    xplane: FileFingerprint
    xpc_plugin: FileFingerprint
    aircraft_acf: FileFingerprint
    aircraft_id: str
    aircraft_package_version: str
    test_mode: str
    random_seed: int | None
    scene: SceneBaseline | FlightSceneBaseline
    authorization_status: Literal["not_granted", "granted"] = "not_granted"

    @property
    def immutable_digest(self) -> str:
        ignored = {"captured_at", "scene", "authorization_status"}
        material = {
            key: value for key, value in self.model_dump(mode="json").items() if key not in ignored
        }
        encoded = json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def assert_compatible(self, current: SessionFingerprint) -> None:
        if self.immutable_digest != current.immutable_digest:
            raise ValueError("Session fingerprint changed; create a new RUN_ID and restart at G0")


def _git_snapshot(root: Path) -> GitSnapshot:
    if not (root / ".git" / "HEAD").is_file():
        return GitSnapshot(available=False, worktree_summary="git metadata unavailable")
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--short"], cwd=root, check=True, capture_output=True, text=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return GitSnapshot(available=False, worktree_summary="git command unavailable")
    return GitSnapshot(available=True, commit=commit, worktree_summary=status or "clean")


def capture_session_fingerprint(
    root: Path,
    run_id: str,
    scene: SceneBaseline | FlightSceneBaseline,
    *,
    aircraft_id: str = "xplane11.laminar.c172sp.steam",
    aircraft_package_version: str = "1.0.0",
    test_mode: str = "strict_zero_write",
    random_seed: int | None = None,
) -> SessionFingerprint:
    root = root.resolve()
    settings = get_settings(root)
    xplane_root = settings.xplane_root
    return SessionFingerprint(
        run_id=run_id,
        project_root=str(root),
        git=_git_snapshot(root),
        python_version=platform.python_version(),
        dependencies=dependency_snapshot(),
        source_sha256=sha256_tree(root, frozenset({".py", ".toml", ".txt"})),
        configs_sha256=sha256_tree(root / "configs", frozenset({".yaml", ".yml", ".json"})),
        sop_sha256=sha256_tree(root / "configs" / "sops"),
        rules_sha256=sha256_tree(root / "configs" / "production_rules"),
        control_sha256=sha256_tree(root / "configs" / "control_models"),
        safety_sha256=sha256_tree(root / "configs" / "safety"),
        xplane=FileFingerprint.capture(xplane_root / "X-Plane.exe"),
        xpc_plugin=FileFingerprint.capture(settings.xpc_plugin_path),
        aircraft_acf=FileFingerprint.capture(settings.c172sp_acf_path),
        aircraft_id=aircraft_id,
        aircraft_package_version=aircraft_package_version,
        test_mode=test_mode,
        random_seed=random_seed,
        scene=scene,
    )
