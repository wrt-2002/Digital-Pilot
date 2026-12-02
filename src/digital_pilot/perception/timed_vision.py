from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from digital_pilot.perception.modules import VisualBuffer, VisualLocationBuffer
from digital_pilot.types import PerceptualObject, PerceptualScene

VisionTimingMode = Literal["legacy", "fixed", "emma"]
TimedVisionMode = Literal["fixed", "emma"]
Vector = tuple[float, float, float]
ObservationFailure = Literal[
    "target_unavailable",
    "sample_invalid",
    "sample_expired",
    "cancelled",
    "simulator_clock_unavailable",
    "simulator_clock_regressed",
    "wait_timeout",
]


class VisionTimingConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    eye_m: Vector
    targets_m: dict[str, Vector]
    default_initial_fixation: str
    fixed_delay_ms: float = Field(default=85.0, gt=0.0)
    max_sample_age_ms: float = Field(default=250.0, gt=0.0)
    # Salvucci (2001), Table 1. Object frequency and deterministic landing are model assumptions.
    encoding_scale_ms: float = Field(default=6.0, gt=0.0)
    eccentricity_exponent_per_deg: float = Field(default=0.4, ge=0.0)
    object_frequency: float = Field(default=0.1, gt=0.0, lt=1.0)
    eye_preparation_ms: float = Field(default=135.0, gt=0.0)
    eye_programming_ms: float = Field(default=50.0, gt=0.0)
    eye_movement_base_ms: float = Field(default=20.0, gt=0.0)
    eye_movement_per_degree_ms: float = Field(default=2.0, ge=0.0)

    @model_validator(mode="after")
    def validate_geometry(self) -> VisionTimingConfig:
        if self.default_initial_fixation not in self.targets_m:
            raise ValueError("Default fixation requires a configured visual target")
        if any(target == self.eye_m for target in self.targets_m.values()):
            raise ValueError("A visual target cannot coincide with the eye point")
        return self

    @classmethod
    def load(cls, path: Path) -> VisionTimingConfig:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class VisualObservation:
    request_id: int
    object_id: str
    requested_at_ms: float
    finished_at_ms: float
    object: PerceptualObject | None
    sample_sequence: int | None = None
    sample_at_ms: float | None = None
    failure: ObservationFailure | None = None


@dataclass
class _Encoding:
    request_id: int
    object_id: str
    requested_at_ms: float
    full_duration_ms: float
    due_ms: float


@dataclass(frozen=True)
class _EyeEvent:
    object_id: str
    due_ms: float


class TimedVisionModule:
    """Deterministic vision driven by a caller's simulation clock, in milliseconds."""

    def __init__(
        self,
        config: VisionTimingConfig,
        mode: TimedVisionMode,
        initial_fixation: str | None = None,
    ) -> None:
        self.config = config
        self.mode = mode
        self.fixation = initial_fixation or config.default_initial_fixation
        if self.fixation not in config.targets_m:
            raise ValueError(f"Unknown initial visual fixation: {self.fixation}")
        self.location_buffer = VisualLocationBuffer()
        self.visual_buffer = VisualBuffer()
        self.now_ms = 0.0
        self._directions = {
            object_id: self._direction(target, config.eye_m)
            for object_id, target in config.targets_m.items()
        }
        self._scene: PerceptualScene | None = None
        self._sample_at_ms = 0.0
        self._stale_signals: frozenset[str] = frozenset()
        self._request_id = 0
        self._encoding: _Encoding | None = None
        self._preparation: _EyeEvent | None = None
        self._landing: _EyeEvent | None = None
        self._results: dict[int, VisualObservation] = {}

    @staticmethod
    def _direction(target: Vector, eye: Vector) -> Vector:
        dx, dy, dz = (coordinate - origin for coordinate, origin in zip(target, eye, strict=True))
        length = math.hypot(dx, dy, dz)
        return dx / length, dy / length, dz / length

    def _eccentricity(self, object_id: str) -> float:
        if self.fixation == object_id:
            return 0.0
        gaze = self._directions[self.fixation]
        target = self._directions[object_id]
        dot = sum(a * b for a, b in zip(gaze, target, strict=True))
        return math.degrees(math.acos(min(1.0, max(-1.0, dot))))

    def _duration_ms(self, object_id: str) -> float:
        if self.mode == "fixed":
            return self.config.fixed_delay_ms
        baseline = -self.config.encoding_scale_ms * math.log(self.config.object_frequency)
        return baseline * math.exp(
            self.config.eccentricity_exponent_per_deg * self._eccentricity(object_id)
        )

    @property
    def next_event_ms(self) -> float:
        encoding = self._encoding.due_ms if self._encoding else math.inf
        landing = self._landing.due_ms if self._landing else math.inf
        # The next preparation may overlap execution, but execution is a single resource.
        preparation = (
            self._preparation.due_ms if self._preparation and not self._landing else math.inf
        )
        return min(encoding, landing, preparation)

    def ingest_scene(
        self,
        scene: PerceptualScene,
        at_ms: float,
        stale_signals: frozenset[str] = frozenset(),
    ) -> None:
        self._advance(at_ms, include_boundary=False)
        self._scene = scene
        self._sample_at_ms = at_ms
        self._stale_signals = stale_signals
        self.advance_to(at_ms)

    def advance_to(self, at_ms: float) -> None:
        self._advance(at_ms, include_boundary=True)

    def advance_before(self, at_ms: float) -> None:
        """Advance the clock while leaving simultaneous events for the caller's next input."""
        self._advance(at_ms, include_boundary=False)

    def request(self, object_id: str) -> int:
        if self._encoding:
            raise RuntimeError("An observation is already in progress")
        self._request_id += 1
        request_id = self._request_id
        self.location_buffer.value = None
        self.visual_buffer.value = None
        if object_id not in self._directions:
            self._results[request_id] = VisualObservation(
                request_id, object_id, self.now_ms, self.now_ms, None, failure="target_unavailable"
            )
            return request_id

        location = self._find(object_id)
        if location is not None:
            self.location_buffer.value = location.model_copy(update={"value": None})
        duration_ms = self._duration_ms(object_id)
        self._encoding = _Encoding(
            request_id, object_id, self.now_ms, duration_ms, self.now_ms + duration_ms
        )
        if self.mode == "emma":
            self._prepare_eye_movement(object_id)
        return request_id

    def take_result(self, request_id: int) -> VisualObservation | None:
        return self._results.pop(request_id, None)

    def cancel(self, request_id: int, reason: ObservationFailure = "cancelled") -> None:
        if self._encoding and self._encoding.request_id == request_id:
            if self._preparation and self._preparation.object_id == self._encoding.object_id:
                self._preparation = None
            self._finish(self._encoding, failure=reason)

    def _prepare_eye_movement(self, object_id: str) -> None:
        if self._preparation and self._preparation.object_id == object_id:
            return
        self._preparation = None
        eventual_fixation = self._landing.object_id if self._landing else self.fixation
        if object_id != eventual_fixation:
            self._preparation = _EyeEvent(object_id, self.now_ms + self.config.eye_preparation_ms)

    def _advance(self, at_ms: float, *, include_boundary: bool) -> None:
        if not math.isfinite(at_ms) or at_ms < self.now_ms:
            raise ValueError("Visual time must be finite and nondecreasing")
        while (due := self.next_event_ms) < at_ms or (include_boundary and due == at_ms):
            self.now_ms = due
            self._advance_eye()
            if self._encoding and self._encoding.due_ms <= due:
                self._complete_encoding(self._encoding)
        self.now_ms = at_ms

    def _advance_eye(self) -> None:
        if self._landing and self._landing.due_ms <= self.now_ms:
            self.fixation = self._landing.object_id
            self._landing = None
            if self._encoding and self._encoding.due_ms > self.now_ms:
                self._update_encoding_rate(self._encoding)
        if self._preparation and not self._landing and self._preparation.due_ms <= self.now_ms:
            target = self._preparation.object_id
            self._preparation = None
            amplitude = self._eccentricity(target)
            if amplitude > 0.0:
                execution_ms = (
                    self.config.eye_programming_ms
                    + self.config.eye_movement_base_ms
                    + self.config.eye_movement_per_degree_ms * amplitude
                )
                self._landing = _EyeEvent(target, self.now_ms + execution_ms)

    def _update_encoding_rate(self, encoding: _Encoding) -> None:
        remaining = (encoding.due_ms - self.now_ms) / encoding.full_duration_ms
        encoding.full_duration_ms = self._duration_ms(encoding.object_id)
        encoding.due_ms = self.now_ms + remaining * encoding.full_duration_ms

    def _find(self, object_id: str) -> PerceptualObject | None:
        if self._scene is None:
            return None
        return next((item for item in self._scene.objects if item.object_id == object_id), None)

    def _complete_encoding(self, encoding: _Encoding) -> None:
        item = self._find(encoding.object_id)
        if item is None:
            self._finish(encoding, failure="target_unavailable")
        elif (
            isinstance(item.value, bool)
            or not isinstance(item.value, int | float)
            or not math.isfinite(item.value)
            or item.semantic_signal in self._stale_signals
        ):
            self._finish(encoding, failure="sample_invalid")
        elif self.now_ms - self._sample_at_ms > self.config.max_sample_age_ms:
            self._finish(encoding, failure="sample_expired")
        else:
            self._finish(encoding, item=item.model_copy(update={"attended": True}))

    def _finish(
        self,
        encoding: _Encoding,
        *,
        item: PerceptualObject | None = None,
        failure: ObservationFailure | None = None,
    ) -> None:
        self._encoding = None
        self.visual_buffer.value = item
        self._results[encoding.request_id] = VisualObservation(
            encoding.request_id,
            encoding.object_id,
            encoding.requested_at_ms,
            self.now_ms,
            item,
            self._scene.snapshot_sequence if self._scene else None,
            self._sample_at_ms if self._scene else None,
            failure,
        )
