import pytest
from test_roll_mission import airborne, channel, guidance

from digital_pilot.control.roll_config import GeoPoint, LateralIntent
from digital_pilot.navigation_flight import (
    NavigationScenario,
    NavigationScenarioConfig,
    offset_point,
)
from digital_pilot.roll_flight_test import RollFlightTestConfig


def state():
    s = airborne(1)
    s.signals.update(
        {
            "position.latitude_deg": 43.4,
            "position.longitude_deg": -80.3,
            "navigation.heading_deg": 359.0,
            "navigation.heading_true_deg": 0.0,
            "navigation.track_true_deg": 0.0,
        }
    )
    return s


def test_heading_crosses_north_and_target_does_not_follow_aircraft():
    scenario = NavigationScenario(NavigationScenarioConfig(kind="heading_hold"))
    s = state()
    intent, trace = scenario.step(s, 0)
    assert intent.heading_magnetic_deg == 14
    assert trace["heading_error_deg"] == 15
    s.signals["navigation.heading_deg"] = 5
    intent, trace = scenario.step(s, 10)
    assert intent.heading_magnetic_deg == 14
    assert trace["heading_error_deg"] == 9
    assert scenario.step(s, 35)[0].heading_magnetic_deg == 359


@pytest.mark.parametrize("cross", [-75, 75])
def test_route_is_fixed_and_switches_only_after_crossing_endpoint(cross):
    scenario = NavigationScenario(
        NavigationScenarioConfig(kind="path_follow", initial_cross_track_m=cross)
    )
    s = state()
    _, trace = scenario.step(s, 0)
    assert trace["cross_track_m"] == pytest.approx(cross, abs=0.01)
    end = scenario.points[1]
    s.signals.update(
        {
            "position.latitude_deg": end.latitude_deg - 0.0001,
            "position.longitude_deg": end.longitude_deg,
        }
    )
    assert scenario.step(s, 30)[1]["segment_index"] == 0
    s.signals["position.latitude_deg"] = end.latitude_deg + 0.0001
    assert scenario.step(s, 31)[1]["segment_index"] == 1
    assert scenario.step(s, 32)[1]["segment_start_s"] == 31


def test_explicit_intent_cannot_change_calibrated_mode():
    roll = channel("direct")
    with pytest.raises(ValueError, match="calibrated guidance mode"):
        roll.prepare(
            guidance(),
            airborne(1),
            0.1,
            intent=LateralIntent(
                mode="path_follow",
                leg_start=GeoPoint(latitude_deg=0, longitude_deg=0),
                leg_end=GeoPoint(latitude_deg=0.01, longitude_deg=0),
            ),
        )


def test_navigation_requires_complete_scenario_and_wraps_longitude():
    with pytest.raises(ValueError):
        RollFlightTestConfig(run_id="test", mode="navigation")
    with pytest.raises(ValueError, match="duration"):
        RollFlightTestConfig(
            run_id="test",
            mode="navigation",
            test_s=64,
            navigation=NavigationScenarioConfig(kind="heading_hold"),
        )
    point = offset_point(GeoPoint(latitude_deg=0, longitude_deg=179.999), 0, 1000)
    assert -180 <= point.longitude_deg < -179
