from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from digital_pilot.types import RunMode


class ModelRunManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    run_id: str = Field(default_factory=lambda: str(uuid4()))
    aircraft_package_id: str
    aircraft_package_version: str
    sop_package_id: str
    sop_package_version: str
    production_rule_set_id: str
    production_rule_set_version: str
    production_rule_set_hash: str
    control_model_id: str
    control_model_version: str
    control_model_config_hash: str
    pilot_profile_id: str
    pilot_profile_version: str = "unknown"
    mission_id: str
    safety_profile_id: str
    software_version: str
    random_seed: int
    start_time: datetime = Field(default_factory=lambda: datetime.now(UTC))
    configuration_hash: str
    run_mode: RunMode
    state_source: str
    duration_s: float = 0.0
    sample_hz: float = 10.0
