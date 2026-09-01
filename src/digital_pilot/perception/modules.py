from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any, Protocol

from digital_pilot.telemetry import TelemetryEvent, TelemetrySink
from digital_pilot.types import (
    AircraftStateSnapshot,
    PerceptualObject,
    PerceptualScene,
    SemanticCategory,
)


@dataclass
class VisualLocationBuffer:
    value: PerceptualObject | None = None


@dataclass
class VisualBuffer:
    value: PerceptualObject | None = None


@dataclass
class AuralLocationBuffer:
    value: PerceptualObject | None = None


@dataclass
class AuralBuffer:
    value: PerceptualObject | None = None


class ScanStrategy(Protocol):
    def regions(self, phase: str, workload: float) -> tuple[str, ...]: ...


class InstrumentScanStrategy:
    def __init__(self, configured: dict[str, list[str]]) -> None:
        self.configured = configured

    def regions(self, phase: str, workload: float) -> tuple[str, ...]:
        selected = list(self.configured.get(phase, self.configured.get("default", [])))
        if workload > 0.8:
            selected = selected[: max(1, len(selected) // 2)]
        return tuple(selected)


class ExternalVisualScanStrategy:
    def regions(self, phase: str, workload: float) -> tuple[str, ...]:
        if phase in {"takeoff", "initial_climb"}:
            return ("outside_forward", "runway_centerline", "primary_flight_instruments")
        return ("outside_forward",)


class PerceptionEventFilter:
    def __init__(self, minimum_salience: float = 0.0) -> None:
        self.minimum_salience = minimum_salience

    def apply(self, objects: tuple[PerceptualObject, ...]) -> tuple[PerceptualObject, ...]:
        return tuple(item for item in objects if item.salience >= self.minimum_salience)


class PerceptualSceneBuilder:
    """Builds a semantic scene; it deliberately has no DataRef knowledge."""

    def __init__(self, object_definitions: list[dict[str, Any]]) -> None:
        self.object_definitions = object_definitions

    def build(
        self,
        snapshot: AircraftStateSnapshot,
        checklist_text: str | None = None,
    ) -> PerceptualScene:
        objects: list[PerceptualObject] = []
        for definition in self.object_definitions:
            signal = definition.get("semantic_signal")
            value = snapshot.signals.get(signal) if signal else definition.get("value")
            objects.append(
                PerceptualObject(
                    **definition,
                    value=value,
                    attended=False,
                )
            )
        for signal, value in snapshot.signals.items():
            if not any(item.semantic_signal == signal for item in objects):
                objects.append(
                    PerceptualObject(
                        object_id=f"state.{signal}",
                        category=SemanticCategory.AIRCRAFT_STATE,
                        semantic_signal=signal,
                        salience=0.4,
                        value=value,
                    )
                )
        if checklist_text:
            objects.append(
                PerceptualObject(
                    object_id="checklist.current_item",
                    category=SemanticCategory.CHECKLIST,
                    visual_region="checklist",
                    salience=0.8,
                    value=checklist_text,
                )
            )
        return PerceptualScene(
            timestamp=snapshot.timestamp,
            objects=tuple(objects),
            snapshot_sequence=snapshot.sequence,
        )


class VisionModule:
    def __init__(self, event_filter: PerceptionEventFilter | None = None) -> None:
        self.location_buffer = VisualLocationBuffer()
        self.visual_buffer = VisualBuffer()
        self.event_filter = event_filter or PerceptionEventFilter()
        self.busy = False

    def locate(self, scene: PerceptualScene, object_id: str) -> PerceptualObject | None:
        self.busy = True
        candidates = self.event_filter.apply(scene.objects)
        self.location_buffer.value = next(
            (item for item in candidates if item.object_id == object_id), None
        )
        self.busy = False
        return self.location_buffer.value

    def encode(self) -> PerceptualObject | None:
        self.busy = True
        self.visual_buffer.value = self.location_buffer.value
        self.busy = False
        return self.visual_buffer.value


class AudioModule:
    def __init__(self) -> None:
        self.location_buffer = AuralLocationBuffer()
        self.aural_buffer = AuralBuffer()
        self.busy = False

    def attend_warning(self, scene: PerceptualScene) -> PerceptualObject | None:
        self.busy = True
        self.location_buffer.value = next(
            (item for item in scene.objects if item.category == SemanticCategory.SOUND_WARNING),
            None,
        )
        self.aural_buffer.value = self.location_buffer.value
        self.busy = False
        return self.aural_buffer.value


class AttentionController:
    def __init__(self, strategy: ScanStrategy) -> None:
        self.strategy = strategy
        self.history: deque[str] = deque(maxlen=256)

    def next_region(self, phase: str, workload: float) -> str | None:
        regions = self.strategy.regions(phase, workload)
        if not regions:
            return None
        previous = self.history[-1] if self.history else None
        try:
            index = (regions.index(previous) + 1) % len(regions) if previous else 0
        except ValueError:
            index = 0
        region = regions[index]
        self.history.append(region)
        return region


class PerceptualSubnetwork:
    def __init__(
        self,
        vision: VisionModule,
        audio: AudioModule,
        attention: AttentionController,
        telemetry: TelemetrySink,
        run_id: str,
        encoding_duration_ms: float = 10.0,
    ) -> None:
        self.vision = vision
        self.audio = audio
        self.attention = attention
        self.telemetry = telemetry
        self.run_id = run_id
        self.encoding_duration_ms = encoding_duration_ms

    def attend(self, scene: PerceptualScene, object_id: str) -> PerceptualObject | None:
        located = self.vision.locate(scene, object_id)
        encoded = self.vision.encode() if located else None
        self.telemetry.emit(
            TelemetryEvent(
                run_id=self.run_id,
                event_type="perception.attend",
                module="vision",
                payload={
                    "requested_object": object_id,
                    "found": encoded is not None,
                    "value": encoded.value if encoded else None,
                    "snapshot_sequence": scene.snapshot_sequence,
                    "duration_ms": self.encoding_duration_ms,
                },
            )
        )
        return encoded
