from __future__ import annotations

from pathlib import Path
from typing import Generic, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, Field

from digital_pilot.mission.sop import Mission, SopPackage
from digital_pilot.simulator.adapter import AircraftPackage


class PilotProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    pilot_profile_id: str
    version: str
    skill_level: str
    flight_experience_hours: float
    competency_ratings: dict[str, float]
    visual_encoding_speed: float
    memory_retrieval_speed: float
    production_execution_time: float
    motor_preparation_time: float
    motor_initiation_time: float
    motor_execution_accuracy: float
    control_gain_profile: dict[str, float]
    risk_tolerance: float
    attention_strategy: str
    workload_sensitivity: float
    random_seed: int
    stochastic_variation: float
    competency_variants: tuple[str, ...] = ()


T = TypeVar("T")


class VersionedMemoryRepository(Generic[T]):
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], T] = {}

    def add(self, item_id: str, version: str, item: T) -> None:
        self._items[(item_id, version)] = item

    def get(self, item_id: str, version: str) -> T:
        try:
            return self._items[(item_id, version)]
        except KeyError as exc:
            raise KeyError(f"Unknown item {item_id}@{version}") from exc


class AircraftRegistry(VersionedMemoryRepository[AircraftPackage]):
    def load(self, root: Path) -> AircraftPackage:
        package = AircraftPackage.load(root)
        self.add(package.package_id, package.version, package)
        return package


class SopRepository(VersionedMemoryRepository[SopPackage]):
    def load(self, path: Path) -> SopPackage:
        package = SopPackage.load(path)
        self.add(package.sop_package_id, package.version, package)
        return package


class MissionRepository(VersionedMemoryRepository[Mission]):
    def load(self, path: Path) -> Mission:
        mission = Mission.load(path)
        self.add(mission.mission_id, mission.version, mission)
        return mission


class PilotProfileRepository(VersionedMemoryRepository[PilotProfile]):
    def load(self, path: Path) -> PilotProfile:
        profile = PilotProfile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        self.add(profile.pilot_profile_id, profile.version, profile)
        return profile


class DatasetRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    dataset_id: str
    version: str
    source: str
    usage: str
    records: list[DatasetMeasure] = Field(default_factory=list)


class DatasetMeasure(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    task: str
    measure: str
    sample_size: int = Field(gt=0)
    cohort: str
    source_location: str
    human_mean: float
    human_sd: float
    model_mean: float | None = None

    def __contains__(self, field_name: object) -> bool:
        return isinstance(field_name, str) and field_name in type(self).model_fields


class DatasetRepository(VersionedMemoryRepository[DatasetRecord]):
    def load(self, path: Path) -> DatasetRecord:
        record = DatasetRecord.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        self.add(record.dataset_id, record.version, record)
        return record
