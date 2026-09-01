from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field


def load_yaml(path: Path) -> dict[str, Any]:
    value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(value, dict):
        raise ValueError(f"Expected YAML mapping in {path}")
    return value


class ProjectConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    root: Path
    aircraft_id: str = "xplane11.laminar.c172sp.steam"
    aircraft_version: str = "1.0.0"
    sop_id: str = "c172sp.steam.phase1_preflight"
    sop_version: str = "1.0.0"
    mission_id: str = "phase1_preflight_takeoff_shadow"
    mission_version: str = "1.0.0"
    pilot_profile_id: str = "reference_standard_pilot"
    pilot_profile_version: str = "1.0.0"
    control_model_id: str = "cascaded_pid"
    control_model_version: str = "1.0.0"
    safety_profile_id: str = "phase1_shadow_only"
    random_seed: int | None = Field(default=None, ge=0, le=4_294_967_295)
    duration_s: float = Field(default=0.0, ge=0.0, le=300.0)
    sample_hz: float = Field(default=10.0, gt=0.0, le=100.0)

    @property
    def configuration_hash(self) -> str:
        material = json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()
        return hashlib.sha256(material).hexdigest()
