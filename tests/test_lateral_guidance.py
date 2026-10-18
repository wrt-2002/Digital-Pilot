import math

import pytest

from digital_pilot.control.lateral_guidance import LateralGuidance
from digital_pilot.control.roll_config import GeoPoint, LateralGuidanceConfig, LateralIntent
from digital_pilot.types import AircraftStateSnapshot


def snapshot(**changes: float) -> AircraftStateSnapshot:
    return AircraftStateSnapshot(aircraft_id="test", source="fixture", signals={
        "attitude.roll_deg": 0, "navigation.heading_deg": 359,
        "airspeed.true_kt": 100, "ground.speed_mps": 50,
        "position.latitude_deg": 0.01, "position.longitude_deg": 0.001,
        "navigation.track_true_deg": 0, "navigation.heading_true_deg": 0,
        **changes,
    })


def test_heading_wrap_units_sign_and_reference_slew() -> None:
    guide = LateralGuidance(LateralGuidanceConfig())
    result = guide.step(LateralIntent(mode="heading_hold", heading_magnetic_deg=1),
                        snapshot(), 0.1)
    assert result.heading_error_deg == 2
    expected = math.degrees(math.atan(100 * 0.5144444444 * math.radians(0.24) / 9.80665))
    assert result.raw_deg == pytest.approx(expected)
    assert 0 < result.reference_deg <= 0.5


def test_turn_rate_limit_produces_speed_dependent_bank() -> None:
    intent = LateralIntent(mode="heading_hold", heading_magnetic_deg=90)
    results = [LateralGuidance(LateralGuidanceConfig()).step(
        intent, snapshot(**{"airspeed.true_kt": speed}), 0.1
    ) for speed in (60, 100)]
    assert 0 < results[0].raw_deg < results[1].raw_deg < 20


def test_reference_initializes_at_actual_and_reverses_continuously() -> None:
    guide = LateralGuidance(LateralGuidanceConfig())
    first = guide.step(LateralIntent(mode="bank_hold", bank_deg=10),
                       snapshot(**{"attitude.roll_deg": 8}), 0.1)
    assert 8 <= first.reference_deg <= 8.5
    second = guide.step(LateralIntent(mode="bank_hold", bank_deg=-10), snapshot(), 0.1)
    assert abs(second.reference_deg - first.reference_deg) <= 0.5 + 1e-12


def test_path_corrects_right_cross_track_to_left_and_rejects_unreachable_wind() -> None:
    intent = LateralIntent(mode="path_follow", leg_start=GeoPoint(
        latitude_deg=0, longitude_deg=0), leg_end=GeoPoint(latitude_deg=0.1, longitude_deg=0))
    guide = LateralGuidance(LateralGuidanceConfig())
    result = guide.step(intent, snapshot(), 0.1)
    assert result.cross_track_m is not None and result.cross_track_m > 100
    assert result.reference_deg < 0
    with pytest.raises(ValueError, match="Wind"):
        guide.step(intent, snapshot(**{"navigation.heading_true_deg": 90}), 0.1)


def test_missing_tas_and_degenerate_leg_fail_explicitly() -> None:
    guide = LateralGuidance(LateralGuidanceConfig())
    state = snapshot()
    del state.signals["airspeed.true_kt"]
    with pytest.raises(ValueError, match="airspeed.true_kt"):
        guide.step(LateralIntent(mode="heading_hold", heading_magnetic_deg=0), state, 0.1)
    point = GeoPoint(latitude_deg=0, longitude_deg=0)
    with pytest.raises(ValueError, match="leg"):
        guide.step(LateralIntent(mode="path_follow", leg_start=point, leg_end=point),
                   snapshot(), 0.1)
