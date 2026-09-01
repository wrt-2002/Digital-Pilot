from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from digital_pilot.types import PerceptualScene


class SituationAwarenessSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    sa1_perception: dict[str, Any]
    sa2_comprehension: dict[str, Any]
    sa3_projection: dict[str, Any]
    unattended_critical: tuple[str, ...]
    stale_states: tuple[str, ...]


class SituationAwarenessModel:
    def assess(
        self,
        scene: PerceptualScene,
        attended_ids: set[str],
        working_memory: dict[str, Any],
        stale_after_s: float = 2.0,
    ) -> SituationAwarenessSnapshot:
        age_s = (datetime.now(UTC) - scene.timestamp).total_seconds()
        unattended = tuple(
            item.object_id
            for item in scene.objects
            if item.salience >= 0.8 and item.object_id not in attended_ids
        )
        stale = (
            tuple(item.semantic_signal or item.object_id for item in scene.objects)
            if age_s > stale_after_s
            else ()
        )
        return SituationAwarenessSnapshot(
            sa1_perception={"attended": sorted(attended_ids)},
            sa2_comprehension={"working_memory": working_memory},
            sa3_projection={"projection": working_memory.get("projection", "not_available")},
            unattended_critical=unattended,
            stale_states=stale,
        )


SituationModel = SituationAwarenessModel
