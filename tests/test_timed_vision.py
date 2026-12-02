from __future__ import annotations

import math
from datetime import UTC, datetime

import pytest

from digital_pilot.perception.timed_vision import TimedVisionModule, VisionTimingConfig
from digital_pilot.types import PerceptualObject, PerceptualScene, SemanticCategory

_BASE_MS = -6.0 * math.log(0.1)


def _config(**overrides: float) -> VisionTimingConfig:
    targets = {}
    for name, angle in {"origin": 0, "near": 3, "middle": 6, "far": 8}.items():
        radians = math.radians(angle)
        targets[name] = (math.sin(radians), 0.0, -math.cos(radians))
    return VisionTimingConfig(
        eye_m=(0.0, 0.0, 0.0),
        targets_m=targets,
        default_initial_fixation="origin",
        **overrides,
    )


def _scene(sequence: int, value: float | None) -> PerceptualScene:
    return PerceptualScene(
        timestamp=datetime.now(UTC),
        snapshot_sequence=sequence,
        objects=tuple(
            PerceptualObject(
                object_id=object_id,
                category=SemanticCategory.COCKPIT_INSTRUMENT,
                semantic_signal=object_id,
                value=value,
            )
            for object_id in ("origin", "near", "middle", "far")
        ),
    )


def test_near_reading_is_delivered_before_landing_and_can_redirect_preparation() -> None:
    vision = TimedVisionModule(_config(max_sample_age_ms=500.0), "emma")
    vision.ingest_scene(_scene(1, 55.0), 0.0)
    near = vision.request("near")
    assert vision.location_buffer.value is not None
    assert vision.location_buffer.value.value is None
    vision.advance_to(45.86)
    assert vision.take_result(near) is None
    assert vision.visual_buffer.value is None
    vision.advance_to(95.87)
    result = vision.take_result(near)
    assert result is not None
    assert result.finished_at_ms == pytest.approx(45.86911)
    assert result.object is vision.visual_buffer.value
    assert vision.fixation == "origin"

    far = vision.request("far")
    vision.advance_to(211.0)
    assert vision.fixation == "origin"
    assert vision.visual_buffer.value is None
    vision.advance_to(316.86)
    assert vision.fixation == "origin"
    vision.advance_to(316.88)
    assert vision.fixation == "far"
    assert vision.take_result(far) is None
    vision.advance_to(322.0)
    result = vision.take_result(far)
    assert result is not None
    assert result.finished_at_ms == pytest.approx(95.87 + 225.807063)


def test_new_encoding_uses_landing_of_in_progress_saccade() -> None:
    vision = TimedVisionModule(_config(max_sample_age_ms=500.0), "emma")
    vision.ingest_scene(_scene(1, 55.0), 0.0)
    first = vision.request("middle")
    second_start = 155.0
    vision.advance_to(second_start)
    assert vision.take_result(first) is not None
    assert vision.fixation == "origin"
    second = vision.request("far")

    old_landing = 217.0
    vision.advance_to(old_landing + 0.01)
    assert vision.fixation == "middle"
    assert vision.take_result(second) is None
    remaining = 1.0 - (old_landing - second_start) / (_BASE_MS * math.exp(0.4 * 8))
    expected = old_landing + remaining * _BASE_MS * math.exp(0.4 * 2)
    vision.advance_to(expected + 0.01)
    result = vision.take_result(second)
    assert result is not None
    assert result.finished_at_ms == pytest.approx(expected)

    # The second saccade had already started preparing at the second request.
    # Its eventual amplitude is 2 degrees from the actual new eye position.
    next_landing = second_start + 135 + 70 + 2 * 2
    vision.advance_to(next_landing - 0.01)
    assert vision.fixation == "middle"
    vision.advance_to(next_landing + 0.01)
    assert vision.fixation == "far"
    assert vision.take_result(second) is None


def test_landing_and_encoding_can_finish_at_same_time() -> None:
    config = _config(
        encoding_scale_ms=205.0,
        eccentricity_exponent_per_deg=0.0,
        object_frequency=math.exp(-1),
        eye_movement_per_degree_ms=0.0,
    )
    vision = TimedVisionModule(config, "emma")
    vision.ingest_scene(_scene(1, 55.0), 0.0)
    request = vision.request("far")
    vision.ingest_scene(_scene(2, 62.0), 205.0)
    result = vision.take_result(request)
    assert result is not None
    assert result.finished_at_ms == 205.0
    assert result.object is not None and result.object.value == 62.0
    assert vision.fixation == "far"
    vision.advance_to(300.0)
    assert vision.take_result(request) is None


def test_later_frame_does_not_backfill_a_finished_observation() -> None:
    vision = TimedVisionModule(_config(), "fixed")
    vision.ingest_scene(_scene(1, 55.0), 0.0)
    request = vision.request("far")
    vision.ingest_scene(_scene(2, 62.0), 80.0)
    assert vision.take_result(request) is None
    assert vision.visual_buffer.value is None
    vision.ingest_scene(_scene(3, 77.0), 100.0)
    result = vision.take_result(request)
    assert result is not None
    assert result.finished_at_ms == 85.0
    assert result.sample_sequence == 2
    assert result.sample_at_ms == 80.0
    assert result.object is not None and result.object.value == 62.0


@pytest.mark.parametrize(
    ("value", "delay", "failure"),
    [
        (None, 85.0, "sample_invalid"),
        (55.0, 251.0, "sample_expired"),
    ],
)
def test_invalid_or_expired_samples_do_not_populate_buffer(
    value: float | None, delay: float, failure: str
) -> None:
    vision = TimedVisionModule(_config(fixed_delay_ms=delay), "fixed")
    vision.ingest_scene(_scene(1, value), 0.0)
    request = vision.request("far")
    vision.advance_to(delay)
    result = vision.take_result(request)
    assert result is not None
    assert result.failure == failure
    assert result.object is None
    assert vision.visual_buffer.value is None


def test_cancelled_request_does_not_deliver_later() -> None:
    vision = TimedVisionModule(_config(), "emma")
    vision.ingest_scene(_scene(1, 55.0), 0.0)
    request = vision.request("far")
    vision.advance_to(20.0)
    vision.cancel(request)
    result = vision.take_result(request)
    assert result is not None
    assert result.failure == "cancelled"
    vision.advance_to(250.0)
    assert vision.take_result(request) is None
    assert vision.visual_buffer.value is None
    assert vision.fixation == "origin"
