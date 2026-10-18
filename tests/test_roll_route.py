import math
from pathlib import Path

import pytest
from test_full_mission import _config
from test_hess_roll import manifest
from test_roll_mission import airborne, guidance

from digital_pilot.control.hess_roll import HessRollControlModel, RollOutputComposer
from digital_pilot.control.lateral_guidance import LateralGuidance
from digital_pilot.control.roll_config import GeoPoint, HessRollManifest, LateralIntent
from digital_pilot.control.roll_mission import MissionRollChannel
from digital_pilot.full_mission import FullMissionStateMachine


def path_channel():
    values = manifest(composition="direct").model_dump(mode="python")
    values["guidance"]["mode"] = "path_follow"
    return MissionRollChannel(HessRollManifest.model_validate(values), context_hash="test",
                              aircraft_id=_config().aircraft_id, mission_config=_config())


def test_route_leg_selection_and_heading_fallback() -> None:
    channel = path_channel()
    assert channel._intent(guidance()).mode == "heading_hold"
    config = _config()
    for i, point in enumerate(config.route.waypoints):
        intent = channel._intent(guidance().model_copy(update={
            "route_waypoint_id": point.waypoint_id,
        }))
        assert intent.leg_end.latitude_deg == point.latitude_deg
        expected = (config.route.waypoints[i-1].latitude_deg if i
                    else config.runway.threshold_lat_deg)
        assert intent.leg_start.latitude_deg == expected
    with pytest.raises(ValueError, match="Unknown"):
        channel._intent(guidance().model_copy(update={"route_waypoint_id": "missing"}))


def test_path_capture_is_opt_in_and_bounded() -> None:
    config = _config()
    end = config.route.waypoints[0]
    along, cross = config.runway.to_runway_frame(end.latitude_deg, end.longitude_deg)
    radius = config.route_geometry.waypoint_capture_radius_m
    lat, lon = config.runway.from_runway_frame(along + radius * 1.5, cross)
    snapshot = airborne(1)
    snapshot.signals.update({"position.latitude_deg": lat, "position.longitude_deg": lon})
    legacy = FullMissionStateMachine(config)
    lateral = FullMissionStateMachine(config, passed_waypoint_capture=True)
    legacy._advance_route(snapshot)
    lateral._advance_route(snapshot)
    assert legacy.route_index == 0
    assert lateral.route_index == 1
    lateral.route_index = 0
    lat, lon = config.runway.from_runway_frame(along + radius * 3, cross)
    snapshot.signals.update({"position.latitude_deg": lat, "position.longitude_deg": lon})
    lateral._advance_route(snapshot)
    assert lateral.route_index == 0


def test_synthetic_hess_path_converges_from_cross_track_offset() -> None:
    model_manifest = manifest(composition="direct")
    core = HessRollControlModel(model_manifest)
    composer = RollOutputComposer(model_manifest.execution)
    guide = LateralGuidance(model_manifest.guidance)
    intent = LateralIntent(
        mode="path_follow", leg_start=GeoPoint(latitude_deg=43, longitude_deg=-80),
        leg_end=GeoPoint(latitude_deg=43.1, longitude_deg=-80),
    )
    north, east, phi, p, track = 0., 150., 0., 0., 0.
    for i in range(1, 1001):
        snapshot = airborne(i)
        snapshot.signals.update({
            "position.latitude_deg": 43 + math.degrees(north / 6371000),
            "position.longitude_deg": -80 + math.degrees(
                east / (6371000*math.cos(math.radians(43)))
            ),
            "navigation.track_true_deg": math.degrees(track),
            "navigation.heading_true_deg": math.degrees(track),
            "ground.speed_mps": 46., "attitude.roll_deg": phi, "rates.roll_deg_s": p,
        })
        reference = guide.step(intent, snapshot, .1)
        raw, _ = core.step(reference.reference_deg, snapshot, .1)
        command, _ = composer.step(raw, 0, .1)
        for _ in range(10):
            p += (-2*p+30*command)*.01
            phi += p*.01
            track += 9.80665*math.tan(math.radians(phi))/46*.01
            north += 46*math.cos(track)*.01
            east += 46*math.sin(track)*.01
    assert abs(east) < 10
    assert abs(phi) < 2


def test_experimental_manifest_remains_unmapped() -> None:
    model = HessRollManifest.load(Path("configs/control_models/hess_roll/manifest.yaml"))
    assert not model.mapping.calibrated
    assert model.execution.composition == "shadow"
