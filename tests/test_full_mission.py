from __future__ import annotations

import asyncio
import csv
import inspect
import json
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
import yaml

from digital_pilot import behavior
from digital_pilot.control.hess_config import (
    HessMissionControlConfig,
    HessModelManifest,
    HessPitchMapping,
)
from digital_pilot.control.mission import HessMissionController
from digital_pilot.flight_control import (
    ControlledFlightXpcGateway,
    FlightAuthorityState,
    FlightControlAuthorityManager,
)
from digital_pilot.full_mission import (
    AbortMode,
    ClosedLoopMissionController,
    CognitiveMissionCoordinator,
    FullMissionConfig,
    FullMissionStateMachine,
    MissionGuidance,
    MissionPhaseState,
    MissionWaypoint,
    RateLimitedPid,
    effective_airspeed_kt,
    wrapped_heading_error,
)
from digital_pilot.mission_execution import (
    FullMissionExecutor,
    JsonlMissionAudit,
    _remaining_cycle_sleep_s,
)
from digital_pilot.mission_metrics import write_mission_metrics
from digital_pilot.perception.mission_vision_capture import MissionVisionRecorder
from digital_pilot.perception.timed_vision import VisionTimingConfig
from digital_pilot.provenance import FlightSceneBaseline, FlightWriteAuthorization
from digital_pilot.types import AircraftStateSnapshot

CONFIG_PATH = Path("configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml")
AIRCRAFT_ID = "xplane11.laminar.c172sp.steam"


def _config() -> FullMissionConfig:
    return FullMissionConfig.load(CONFIG_PATH)


def _signals(**updates: float | bool) -> dict[str, float | bool]:
    values: dict[str, float | bool] = {
        "attitude.pitch_deg": 0.0,
        "attitude.roll_deg": 0.0,
        "navigation.heading_deg": 74.0,
        "airspeed.indicated_kt": 0.0,
        "altitude.msl_ft": 1054.0,
        "altitude.agl_ft": 0.0,
        "vertical_speed.fpm": 0.0,
        "ground.speed_mps": 0.0,
        "position.latitude_deg": 43.4579304,
        "position.longitude_deg": -80.3897426,
        "controls.parking_brake_ratio": 1.0,
        "controls.elevator_trim_ratio": 0.0,
        "engine.running": False,
        "engine.rpm": 0.0,
        "engine.oil_pressure_psi": 0.0,
        "airframe.on_ground": True,
        "automation.autopilot_engaged": False,
        "pilot_input.pitch": 0.0,
        "pilot_input.roll": 0.0,
        "pilot_input.yaw": 0.0,
        "engine.mixture_ratio": 0.0,
        "engine.throttle_ratio": 0.0,
        "wing.flap_ratio": 0.0,
        "electrical.master": False,
        "avionics.master": False,
        "doors.cabin_open": False,
        "fuel.total_lb": 200.0,
        "fuel.selector_position": 4.0,
        "lighting.beacon": False,
        "lighting.strobe": False,
        "lighting.landing": False,
        "lighting.navigation": False,
        "lighting.taxi": False,
        "ignition.key_position": 0.0,
        "instruments.barometer_inhg": 29.92,
        "instruments.vacuum_inhg": 5.0,
    }
    values.update(updates)
    return values


def _snapshot(sequence: int = 1, **updates: float | bool) -> AircraftStateSnapshot:
    signals: dict[str, float | bool | str | list[float]] = _signals(**updates)
    return AircraftStateSnapshot(
        timestamp=datetime.now(UTC),
        sequence=sequence,
        request_sequence=sequence,
        simulator_time_s=float(sequence),
        aircraft_id=AIRCRAFT_ID,
        aircraft_identity_token=AIRCRAFT_ID,
        signals=signals,
        source="fixture",
    )


def _scene() -> FlightSceneBaseline:
    return FlightSceneBaseline(
        simulator_desktop_only=True,
        aircraft_id=AIRCRAFT_ID,
        airport_icao="CYKF",
        runway_id="08",
        checkpoint_id="cykf08.threshold.cold_dark",
        scenario_id="CYKF_RWY08_FULL_MISSION",
        scenario_version="1.0.0",
        weather_profile_id="xu2024.cykf.clear_calm_24c",
        payload_profile_id="c172sp.standard",
        center_of_gravity_profile_id="c172sp.standard",
        failure_profile_id="none",
        multiplayer_disabled=True,
        external_systems_disconnected=True,
        no_control_conflict=True,
        emergency_stop_ready=True,
        operator_monitoring=True,
        emergency_stop_method="local runner emergency stop",
    )


def _hess_mission_controller(*, live_write_approved: bool = False) -> HessMissionController:
    manifest = HessModelManifest.load(
        Path("configs/control_models/hess/manifest.yaml")
    )
    parameters = manifest.resolve_parameters(
        profile_id="test-pilot",
        profile_version="1.0.0",
        skill_level="experienced",
    )
    return HessMissionController(
        _config(),
        parameters,
        HessPitchMapping(pitch_gain_ratio_per_n=0.1, pitch_sign=1.0),
        live_write_approved=live_write_approved,
        calibration_id="test-calibration" if live_write_approved else None,
    )


def test_mission_guidance_bridges_to_bound_cognitive_command() -> None:
    snapshot = _snapshot()
    guidance = MissionGuidance(
        phase=MissionPhaseState.CLIMB,
        target_heading_deg=74.0,
        target_airspeed_kt=70.0,
        target_altitude_ft=3000.0,
        target_pitch_deg=7.0,
        target_roll_deg=0.0,
        target_throttle=1.0,
        route_waypoint_id="return.outbound",
        source_rule_id="mission.cykf08.climb",
    )

    command = guidance.to_flight_guidance(snapshot, valid_for_s=0.5)

    assert command.phase == MissionPhaseState.CLIMB.value
    assert command.source_rule_id == guidance.source_rule_id
    assert command.target.pitch_deg == 7.0
    assert command.target.heading_deg == 74.0
    assert command.aircraft_id == snapshot.aircraft_id
    assert command.aircraft_identity_token == snapshot.aircraft_identity_token
    assert command.simulator_time_s == snapshot.simulator_time_s
    assert command.valid_for_s == 0.5


def test_full_mission_state_machine_accepts_hess_pitch_controller() -> None:
    machine = FullMissionStateMachine(_config())

    step = machine.step(_snapshot(), _hess_mission_controller(), 0.1)

    assert step.control.control_model_id == "hess"
    assert step.control.metadata["axis_ownership"] == {
        "pitch": "hess",
        "roll": "cykf08_closed_loop_v1",
        "yaw": "cykf08_closed_loop_v1",
        "throttle": "cykf08_closed_loop_v1",
    }
    assert step.control.metadata["cognitive_trace_id"]
    assert step.control.metadata["cognitive_snapshot_sequence"] == 1
    assert step.control.metadata["production_rule_id"] == step.guidance.source_rule_id
    assert step.control.metadata["mission_phase"] == step.phase.value


def test_hess_mission_uses_shared_energy_to_pitch_reference() -> None:
    config = _config()
    controller = _hess_mission_controller()
    guidance = MissionGuidance(
        phase=MissionPhaseState.CLIMB,
        target_heading_deg=74.0,
        target_airspeed_kt=70.0,
        target_altitude_ft=3000.0,
        target_pitch_deg=8.0,
        target_roll_deg=0.0,
        target_throttle=1.0,
        source_rule_id="mission.cykf08.climb",
    )
    snapshot = _snapshot(**{"airspeed.indicated_kt": 0.0})
    expected = max(
        config.targets.climb_pitch_min_deg,
        min(config.targets.climb_pitch_max_deg, 8.0 - 70.0 * 0.15),
    )

    output = controller.compute(guidance, snapshot, 0.1)

    assert output.metadata["target_pitch_deg"] == expected
    assert output.metadata["target_pitch_deg"] != guidance.target_pitch_deg


def test_hess_mission_holds_intent_and_tolerates_simulator_jitter() -> None:
    controller = _hess_mission_controller()
    guidance = MissionGuidance(
        phase=MissionPhaseState.CLIMB,
        target_heading_deg=74.0,
        target_airspeed_kt=70.0,
        target_altitude_ft=3000.0,
        target_pitch_deg=8.0,
        target_roll_deg=0.0,
        target_throttle=1.0,
        source_rule_id="mission.cykf08.climb",
    )
    first_snapshot = _snapshot().model_copy(update={"simulator_time_s": 1.0})
    second_snapshot = _snapshot(
        sequence=2,
        **{"airspeed.indicated_kt": 10.0},
    ).model_copy(update={"simulator_time_s": 1.11})

    first = controller.compute(guidance, first_snapshot, 0.1)
    second = controller.compute(guidance, second_snapshot, 0.11)

    assert second.metadata["source_command_id"] == first.metadata["source_command_id"]
    assert controller.control_period_s == pytest.approx(0.1)


def _authorization(run_id: str = "20260825-200000") -> FlightWriteAuthorization:
    scene = _scene()
    return FlightWriteAuthorization(
        run_id=run_id,
        basis="standing_instruction",
        received_at=datetime.now(UTC),
        allowed_stages=("G12", "G13", "G14"),
        aircraft_id=AIRCRAFT_ID,
        scene=scene,
        standing_instruction="local ARM confirmation",
    )


def test_config_sources_route_and_runway_round_trip() -> None:
    config = _config()
    assert config.config_id == "CYKF_RWY08_FULL_MISSION"
    start_actions = config.actions_for(MissionPhaseState.ENGINE_START)
    start_ids = [action.action_id for action in start_actions]
    crank_id = "start.crank_and_advance_mixture"
    assert start_ids.index("start.ignition_both") < start_ids.index(crank_id)
    crank = next(action for action in start_actions if action.action_id == crank_id)
    assert crank.kind == "command_hold"
    assert crank.command == "sim/starters/engage_starter_1"
    assert crank.verification_value == 3.0
    assert crank.outcome_signal == "engine.rpm"
    assert 2100.0 < config.runway.length_m < 2200.0
    assert abs(wrapped_heading_error(config.runway.magnetic_heading_deg, 74.0)) < 0.01
    assert config.landing_debug_checkpoint.waypoint_id == "return.final"
    assert config.landing_debug_checkpoint.position_tolerance_m == 450.0
    latitude, longitude = config.runway.from_runway_frame(2500.0, 500.0)
    along, cross = config.runway.to_runway_frame(latitude, longitude)
    assert along == pytest.approx(2500.0, abs=0.1)
    assert cross == pytest.approx(500.0, abs=0.1)
    assert [item.waypoint_id for item in config.route.waypoints] == [
        "return.outbound",
        "return.crosswind",
        "return.downwind",
        "return.base",
        "return.final",
        "runway.threshold",
    ]
    route = config.route.waypoints
    assert route[2].target_airspeed_kt == 85.0
    assert route[3].target_airspeed_kt == 65.0
    leg_headings = [
        config.runway.bearing_to(
            route[index].latitude_deg,
            route[index].longitude_deg,
            route[index + 1].latitude_deg,
            route[index + 1].longitude_deg,
        )
        for index in range(len(route) - 1)
    ]
    assert leg_headings == pytest.approx([344.0, 254.0, 164.0, 74.0, 74.0], abs=1.0)


def test_config_rejects_unknown_source_and_heading_disagreement() -> None:
    data = _config().model_dump(mode="python")
    data["route_geometry"]["source_key"] = "unresolved"
    with pytest.raises(ValueError, match="unresolved source"):
        FullMissionConfig.model_validate(data)
    data = _config().model_dump(mode="python")
    data["targets"]["runway_heading_deg"] = 90.0
    with pytest.raises(ValueError, match="headings disagree"):
        FullMissionConfig.model_validate(data)
    data = _config().model_dump(mode="python")
    data["route_geometry"]["final_capture_radius_m"] = 100.0
    with pytest.raises(ValueError, match="Final capture radius"):
        FullMissionConfig.model_validate(data)


def test_config_rejects_incomplete_or_unsafe_procedure_order() -> None:
    data = _config().model_dump(mode="python")
    data["phase_actions"] = [
        plan for plan in data["phase_actions"] if plan["phase"] != MissionPhaseState.PREFLIGHT
    ]
    with pytest.raises(ValueError, match="missing phase plans"):
        FullMissionConfig.model_validate(data)

    data = _config().model_dump(mode="python")
    engine_start = next(
        plan for plan in data["phase_actions"] if plan["phase"] == MissionPhaseState.ENGINE_START
    )
    actions = list(engine_start["actions"])
    prime = next(i for i, item in enumerate(actions) if item["action_id"] == "start.prime_rich")
    pump = next(i for i, item in enumerate(actions) if item["action_id"] == "start.fuel_pump_on")
    actions[prime], actions[pump] = actions[pump], actions[prime]
    engine_start["actions"] = actions
    with pytest.raises(ValueError, match="order is unsafe"):
        FullMissionConfig.model_validate(data)


def test_rate_limited_pid_has_anti_windup_and_reset() -> None:
    config = _config().pitch_controller
    controller = RateLimitedPid(config)
    first = controller.update(1000.0, 0.1)
    assert first == pytest.approx(config.max_rate_per_s * 0.1)
    for _ in range(100):
        controller.update(1000.0, 0.1)
    assert controller.previous_output <= config.maximum
    assert config.integral_minimum <= controller.integral <= config.integral_maximum
    controller.reset(0.2)
    assert controller.integral == 0.0
    assert controller.previous_error is None
    assert controller.previous_output == 0.2
    with pytest.raises(ValueError, match="advancing"):
        controller.update(1.0, 0.0)


def test_closed_loop_output_is_limited_and_heading_wraps() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    controller = ClosedLoopMissionController(config)
    machine.start_at(MissionPhaseState.TAKEOFF_ROLL)
    step = machine.step(
        _snapshot(
            **{
                "navigation.heading_deg": 73.0,
                "engine.running": True,
                "engine.rpm": 900.0,
                "engine.oil_pressure_psi": 60.0,
            }
        ),
        controller,
        0.1,
        phase_actions_verified=False,
    )
    assert -0.45 <= step.control.pitch <= 0.45
    assert -0.40 <= step.control.roll <= 0.40
    assert -0.50 <= step.control.yaw <= 0.50
    assert step.control.yaw > 0.0
    assert step.control.throttle == 1.0
    assert wrapped_heading_error(1.0, 359.0) == 2.0
    assert (
        effective_airspeed_kt(_snapshot(**{"airspeed.indicated_kt": 0.0, "airspeed.true_kt": 20.0}))
        == 20.0
    )
    frozen = _snapshot(
        **{
            "airspeed.indicated_kt": 0.0,
            # Frozen scene handoff must ignore stale derived TAS from a prior flight.
            "airspeed.true_kt": 91.0,
            "simulator.planepath_override": 1.0,
            "velocity.local_x_mps": 30.0,
            "velocity.local_y_mps": -1.5,
            "velocity.local_z_mps": -14.0,
        }
    )
    assert effective_airspeed_kt(frozen) == pytest.approx(64.43, abs=0.1)
    assert (
        effective_airspeed_kt(
            frozen.model_copy(
                update={
                    "signals": {
                        **frozen.signals,
                        "simulator.planepath_override": 0.0,
                    }
                }
            )
        )
        == 91.0
    )


def test_level_controller_uses_altitude_and_vertical_speed_feedback() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    machine.start_at(MissionPhaseState.CRUISE)
    low_controller = ClosedLoopMissionController(config)
    high_controller = ClosedLoopMissionController(config)
    low = machine._guidance(_snapshot(**{"altitude.msl_ft": 3800.0}))
    high = machine._guidance(_snapshot(**{"altitude.msl_ft": 4200.0}))
    low_output = low_controller.compute(
        low,
        _snapshot(**{"altitude.msl_ft": 3800.0, "vertical_speed.fpm": -200.0}),
        0.1,
    )
    high_output = high_controller.compute(
        high,
        _snapshot(**{"altitude.msl_ft": 4200.0, "vertical_speed.fpm": 200.0}),
        0.1,
    )
    assert low_output.pitch > high_output.pitch


def test_operational_envelope_rejects_runway_and_airborne_excursions() -> None:
    config = _config()
    controller = ClosedLoopMissionController(config)
    machine = FullMissionStateMachine(config)
    machine.start_at(MissionPhaseState.TAKEOFF_ROLL)
    latitude, longitude = config.runway.from_runway_frame(100.0, 25.0)
    runway = machine.step(
        _snapshot(
            **{
                "engine.running": True,
                "position.latitude_deg": latitude,
                "position.longitude_deg": longitude,
            }
        ),
        controller,
        0.1,
    )
    assert runway.phase is MissionPhaseState.ABORTED
    assert "cross-track" in runway.reasons[0]

    machine.start_at(MissionPhaseState.CLIMB)
    airborne = machine.step(
        _snapshot(
            **{
                "engine.running": True,
                "airframe.on_ground": False,
                "airspeed.indicated_kt": 75.0,
                "attitude.roll_deg": 35.0,
            }
        ),
        ClosedLoopMissionController(config),
        0.1,
    )
    assert airborne.phase is MissionPhaseState.ABORTED
    assert "bank angle" in airborne.reasons[0]


def test_cognitive_trace_links_perception_memory_production_and_guidance() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    controller = ClosedLoopMissionController(config)
    machine.start_at(MissionPhaseState.CLIMB)
    snapshot = _snapshot(
        **{
            "engine.running": True,
            "engine.rpm": 2400.0,
            "engine.oil_pressure_psi": 60.0,
            "airframe.on_ground": False,
            "controls.parking_brake_ratio": 0.0,
            "airspeed.indicated_kt": 75.0,
            "altitude.msl_ft": 2500.0,
            "altitude.agl_ft": 1446.0,
            "vertical_speed.fpm": 700.0,
        }
    )
    step = machine.step(snapshot, controller, 0.1)
    trace = CognitiveMissionCoordinator().evaluate(snapshot, step.guidance)
    assert trace.snapshot_sequence == snapshot.sequence
    assert trace.phase is MissionPhaseState.CLIMB
    assert trace.production_rule_id == "mission.cykf08.climb"
    assert "sop.cykf08.climb" in trace.memory_retrievals
    assert set(trace.attended_signals) == set(trace.perceptual_evidence)
    assert trace.perceptual_evidence["airspeed.effective_kt"] == 75.0
    assert trace.guidance == step.guidance


def test_descent_guidance_damps_downward_vertical_speed() -> None:
    config = _config()

    def guidance_pitch(vertical_speed_fpm: float) -> float:
        machine = FullMissionStateMachine(config)
        machine.start_at(MissionPhaseState.DESCENT, route_index=2)
        snapshot = _snapshot(
            **{
                "engine.running": True,
                "engine.rpm": 2200.0,
                "airframe.on_ground": False,
                "controls.parking_brake_ratio": 0.0,
                "airspeed.indicated_kt": 85.0,
                "altitude.msl_ft": 2500.0,
                "altitude.agl_ft": 1446.0,
                "vertical_speed.fpm": vertical_speed_fpm,
            }
        )
        return machine.step(
            snapshot, ClosedLoopMissionController(config), 0.1
        ).guidance.target_pitch_deg

    assert guidance_pitch(-500.0) > guidance_pitch(0.0)


def test_every_operational_phase_has_sop_and_production_rule() -> None:
    rules_path = Path("configs/production_rules/tasks/full_mission/cykf08.yaml")
    sop_path = Path("configs/sops/c172sp.steam.cykf08_full_mission/1.0.0.yaml")
    rules = yaml.safe_load(rules_path.read_text(encoding="utf-8"))["rules"]
    steps = yaml.safe_load(sop_path.read_text(encoding="utf-8"))["steps"]
    expected = {
        phase.value
        for phase in MissionPhaseState
        if phase
        not in {
            MissionPhaseState.COLD_DARK,
            MissionPhaseState.COMPLETE,
            MissionPhaseState.ABORTED,
        }
    }
    assert {item["test_cases"][0]["phase"] for item in rules} == expected
    assert {item["phase"] for item in steps} == expected
    assert all(
        item["test_cases"][0].get("attend") and item["test_cases"][0].get("retrieve")
        for item in rules
    )
    assert all(item.get("verification") and item.get("failure_action") for item in steps)


def test_complete_nominal_state_chain() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    controller = ClosedLoopMissionController(config)
    sequence = 0

    def advance(dt_s: float = 1.0, **signals: float | bool) -> MissionPhaseState:
        nonlocal sequence
        sequence += 1
        return machine.step(
            _snapshot(sequence, **signals), controller, dt_s, phase_actions_verified=True
        ).phase

    assert advance() is MissionPhaseState.PREFLIGHT
    assert advance() is MissionPhaseState.ENGINE_START
    running = {
        "engine.running": True,
        "engine.rpm": 900.0,
        "engine.oil_pressure_psi": 60.0,
    }
    assert advance(**running) is MissionPhaseState.BEFORE_TAKEOFF
    assert advance(**running) is MissionPhaseState.TAKEOFF_ROLL
    assert advance(**{**running, "airspeed.indicated_kt": 55.0}) is MissionPhaseState.ROTATE
    airborne = {
        **running,
        "airframe.on_ground": False,
        "controls.parking_brake_ratio": 0.0,
        "airspeed.indicated_kt": 75.0,
        "vertical_speed.fpm": 700.0,
    }
    assert advance(**{**airborne, "altitude.agl_ft": 20.0}) is MissionPhaseState.INITIAL_CLIMB
    assert advance(**{**airborne, "altitude.agl_ft": 150.0}) is MissionPhaseState.CLIMB
    level = {
        **airborne,
        "altitude.msl_ft": 4000.0,
        "altitude.agl_ft": 2946.0,
        "vertical_speed.fpm": 0.0,
        "airspeed.indicated_kt": 105.0,
    }
    assert advance(**level) is MissionPhaseState.LEVEL_OFF
    for _ in range(5):
        phase = advance(**level)
    assert phase is MissionPhaseState.CRUISE
    for _ in range(60):
        phase = advance(**level)
    assert phase is MissionPhaseState.RETURN
    for waypoint in config.route.waypoints[:-1]:
        phase = advance(
            **{
                **level,
                "position.latitude_deg": waypoint.latitude_deg,
                "position.longitude_deg": waypoint.longitude_deg,
                "altitude.msl_ft": waypoint.altitude_ft,
                "altitude.agl_ft": max(15.0, waypoint.altitude_ft - 1054.0),
                "airspeed.indicated_kt": waypoint.target_airspeed_kt,
                "vertical_speed.fpm": -400.0,
            },
        )
    assert phase is MissionPhaseState.APPROACH
    assert (
        advance(
            **{
                **airborne,
                "position.latitude_deg": config.runway.threshold_lat_deg,
                "position.longitude_deg": config.runway.threshold_lon_deg,
                "altitude.msl_ft": 1069.0,
                "altitude.agl_ft": 15.0,
                "airspeed.indicated_kt": 65.0,
                "vertical_speed.fpm": -300.0,
            },
        )
        is MissionPhaseState.FLARE
    )
    touchdown = {
        **running,
        "airframe.on_ground": True,
        "controls.parking_brake_ratio": 0.0,
        "altitude.agl_ft": 0.0,
        "airspeed.indicated_kt": 45.0,
        "vertical_speed.fpm": 0.0,
    }
    assert advance(**{**touchdown, "ground.speed_mps": 20.0}) is MissionPhaseState.TOUCHDOWN
    assert advance(**{**touchdown, "ground.speed_mps": 3.0}) is MissionPhaseState.ROLLOUT
    assert advance(**{**touchdown, "ground.speed_mps": 0.2}) is MissionPhaseState.STOP
    stopped = {
        **touchdown,
        "ground.speed_mps": 0.0,
        "controls.parking_brake_ratio": 1.0,
    }
    assert advance(**stopped) is MissionPhaseState.AFTER_LANDING
    assert advance(**stopped) is MissionPhaseState.SHUTDOWN
    shut_down = {**stopped, "engine.running": False, "engine.rpm": 0.0}
    assert advance(**shut_down) is MissionPhaseState.COMPLETE
    assert machine.completed[0] is MissionPhaseState.COLD_DARK
    assert MissionPhaseState.CRUISE in machine.completed


def test_unstable_approach_goes_around_then_aborts_second_attempt() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    controller = ClosedLoopMissionController(config)
    machine.start_at(MissionPhaseState.APPROACH, route_index=len(config.route.waypoints) - 1)
    latitude, longitude = config.runway.from_runway_frame(-1000.0, 200.0)
    unstable = _snapshot(
        **{
            "position.latitude_deg": latitude,
            "position.longitude_deg": longitude,
            "altitude.msl_ft": 1454.0,
            "altitude.agl_ft": 400.0,
            "airspeed.indicated_kt": 90.0,
            "vertical_speed.fpm": -1000.0,
            "airframe.on_ground": False,
            "controls.parking_brake_ratio": 0.0,
            "engine.running": True,
            "engine.rpm": 2400.0,
            "engine.oil_pressure_psi": 60.0,
        }
    )
    step = machine.step(unstable, controller, 0.1)
    for _ in range(10):
        step = machine.step(unstable, controller, 0.1)
    assert step.phase is MissionPhaseState.GO_AROUND
    assert step.abort_mode is AbortMode.GO_AROUND
    assert "cross-track" in step.reasons[0]
    assert "sink rate" in step.reasons[0]
    assert "effective airspeed" in step.reasons[0]
    climb = unstable.model_copy(
        update={
            "sequence": 2,
            "signals": {
                **unstable.signals,
                "altitude.agl_ft": 200.0,
                "vertical_speed.fpm": 700.0,
            },
        }
    )
    assert machine.step(climb, controller, 0.1).phase is MissionPhaseState.RETURN
    machine.start_at(MissionPhaseState.APPROACH, route_index=len(config.route.waypoints) - 1)
    machine._go_around_count = 1
    for _ in range(11):
        step = machine.step(unstable, controller, 0.1)
    assert step.phase is MissionPhaseState.GO_AROUND
    assert machine.step(climb, controller, 0.1).phase is MissionPhaseState.ABORTED


def test_single_approach_boundary_sample_does_not_trigger_go_around() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    controller = ClosedLoopMissionController(config)
    machine.start_at(
        MissionPhaseState.APPROACH,
        route_index=len(config.route.waypoints) - 1,
    )
    latitude, longitude = config.runway.from_runway_frame(-1000.0, 0.0)
    base = {
        "position.latitude_deg": latitude,
        "position.longitude_deg": longitude,
        "altitude.msl_ft": 1454.0,
        "altitude.agl_ft": 400.0,
        "vertical_speed.fpm": -500.0,
        "airframe.on_ground": False,
        "controls.parking_brake_ratio": 0.0,
        "engine.running": True,
        "engine.rpm": 2200.0,
    }
    assert (
        machine.step(
            _snapshot(**{**base, "airspeed.indicated_kt": 75.1}),
            controller,
            0.1,
        ).phase
        is MissionPhaseState.APPROACH
    )
    assert (
        machine.step(
            _snapshot(**{**base, "airspeed.indicated_kt": 74.9}),
            controller,
            0.1,
        ).phase
        is MissionPhaseState.APPROACH
    )


def test_discovery_approach_records_instability_without_forcing_go_around() -> None:
    config = _config()
    machine = FullMissionStateMachine(
        config,
        approach_deviations_are_advisory=True,
    )
    controller = ClosedLoopMissionController(config)
    machine.start_at(
        MissionPhaseState.APPROACH,
        route_index=len(config.route.waypoints) - 1,
    )
    latitude, longitude = config.runway.from_runway_frame(-1000.0, 200.0)
    unstable = _snapshot(
        **{
            "position.latitude_deg": latitude,
            "position.longitude_deg": longitude,
            "altitude.msl_ft": 1454.0,
            "altitude.agl_ft": 400.0,
            "airspeed.indicated_kt": 90.0,
            "vertical_speed.fpm": -1000.0,
            "airframe.on_ground": False,
            "controls.parking_brake_ratio": 0.0,
            "engine.running": True,
            "engine.rpm": 2200.0,
        }
    )
    step = machine.step(unstable, controller, 0.1)
    for _ in range(10):
        step = machine.step(unstable, controller, 0.1)
    assert step.phase is MissionPhaseState.APPROACH
    assert step.abort_mode is AbortMode.NONE
    assert step.reasons and "advisory unstable approach" in step.reasons[0]
    assert machine.go_around_count == 0


def test_approach_guidance_intercepts_threshold_instead_of_flying_parallel() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    controller = ClosedLoopMissionController(config)
    machine.start_at(
        MissionPhaseState.APPROACH,
        route_index=len(config.route.waypoints) - 1,
    )
    latitude, longitude = config.runway.from_runway_frame(-3000.0, 75.0)
    snapshot = _snapshot(
        **{
            "position.latitude_deg": latitude,
            "position.longitude_deg": longitude,
            "altitude.msl_ft": 1554.0,
            "altitude.agl_ft": 500.0,
            "airspeed.indicated_kt": 65.0,
            "vertical_speed.fpm": -500.0,
            "airframe.on_ground": False,
            "controls.parking_brake_ratio": 0.0,
            "engine.running": True,
            "engine.rpm": 2200.0,
        }
    )
    step = machine.step(snapshot, controller, 0.1)
    expected = config.runway.magnetic_heading_deg + 75.0 * 0.05
    assert step.guidance.target_heading_deg == pytest.approx(expected)
    assert abs(wrapped_heading_error(step.guidance.target_heading_deg, 74.0)) > 0.5
    expected_agl = (config.targets.final_intercept_altitude_ft - config.runway.elevation_ft) * (
        (3000.0 + config.targets.touchdown_target_along_m) / config.route_geometry.final_intercept_m
    )
    assert step.guidance.target_altitude_ft == pytest.approx(
        config.runway.elevation_ft + expected_agl
    )


def test_approach_energy_protection_prioritizes_speed_over_glide_recapture() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    controller = ClosedLoopMissionController(config)
    machine.start_at(
        MissionPhaseState.APPROACH,
        route_index=len(config.route.waypoints) - 1,
    )
    latitude, longitude = config.runway.from_runway_frame(-3000.0, 0.0)
    snapshot = _snapshot(
        **{
            "position.latitude_deg": latitude,
            "position.longitude_deg": longitude,
            "altitude.msl_ft": 1254.0,
            "altitude.agl_ft": 200.0,
            "airspeed.indicated_kt": 52.0,
            "vertical_speed.fpm": -400.0,
            "airframe.on_ground": False,
            "controls.parking_brake_ratio": 0.0,
            "engine.running": True,
            "engine.rpm": 2200.0,
        }
    )
    step = machine.step(snapshot, controller, 0.1)
    assert step.guidance.target_pitch_deg <= -1.0
    assert step.guidance.target_throttle >= 0.9


def test_approach_low_path_recovery_adds_pitch_and_power() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    controller = ClosedLoopMissionController(config)
    machine.start_at(
        MissionPhaseState.APPROACH,
        route_index=len(config.route.waypoints) - 1,
    )
    latitude, longitude = config.runway.from_runway_frame(-1600.0, 10.0)
    snapshot = _snapshot(
        **{
            "position.latitude_deg": latitude,
            "position.longitude_deg": longitude,
            "altitude.msl_ft": 1300.0,
            "altitude.agl_ft": 65.0,
            "airspeed.indicated_kt": 64.0,
            "vertical_speed.fpm": -275.0,
            "airframe.on_ground": False,
            "controls.parking_brake_ratio": 0.0,
            "engine.running": True,
            "engine.rpm": 2200.0,
        }
    )
    step = machine.step(snapshot, controller, 0.1)
    assert step.guidance.target_pitch_deg >= 5.0
    assert step.guidance.target_throttle >= 0.65

    # Recovery remains latched through the former 75 ft threshold instead of
    # rapidly alternating between powered recovery and idle descent.
    lat2, lon2 = config.runway.from_runway_frame(-1600.0, 5.0)
    closer = snapshot.model_copy(
        update={
            "sequence": snapshot.sequence + 1,
            "signals": {
                **snapshot.signals,
                "position.latitude_deg": lat2,
                "position.longitude_deg": lon2,
                "altitude.agl_ft": 150.0,
                "vertical_speed.fpm": -75.0,
            },
        }
    )
    latched = machine.step(closer, controller, 0.1)
    assert latched.guidance.target_pitch_deg >= 4.0
    assert latched.guidance.target_throttle >= 0.65


def test_discovery_unexpected_ground_contact_enters_braking_chain() -> None:
    config = _config()
    machine = FullMissionStateMachine(
        config,
        approach_deviations_are_advisory=True,
    )
    controller = ClosedLoopMissionController(config)
    machine.start_at(
        MissionPhaseState.APPROACH,
        route_index=len(config.route.waypoints) - 1,
    )
    latitude, longitude = config.runway.from_runway_frame(-3000.0, 25.0)
    contact = _snapshot(
        **{
            "position.latitude_deg": latitude,
            "position.longitude_deg": longitude,
            "altitude.msl_ft": config.runway.elevation_ft,
            "altitude.agl_ft": 0.0,
            "airspeed.indicated_kt": 43.0,
            "ground.speed_mps": 22.0,
            "vertical_speed.fpm": 0.0,
            "airframe.on_ground": True,
            "controls.parking_brake_ratio": 0.0,
            "engine.running": True,
            "engine.rpm": 1500.0,
        }
    )
    step = machine.step(contact, controller, 0.1)
    assert step.phase is MissionPhaseState.TOUCHDOWN
    assert step.abort_mode is AbortMode.NONE
    assert step.reasons and "unexpected approach ground contact" in step.reasons[0]
    assert step.control.throttle == 0.0


def test_touchdown_guidance_recenters_before_runway_limit() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    controller = ClosedLoopMissionController(config)
    machine.start_at(
        MissionPhaseState.TOUCHDOWN,
        route_index=len(config.route.waypoints) - 1,
    )
    latitude, longitude = config.runway.from_runway_frame(800.0, 18.0)
    snapshot = _snapshot(
        **{
            "position.latitude_deg": latitude,
            "position.longitude_deg": longitude,
            "altitude.msl_ft": config.runway.elevation_ft,
            "altitude.agl_ft": 0.0,
            "airspeed.indicated_kt": 35.0,
            "ground.speed_mps": 16.0,
            "vertical_speed.fpm": 0.0,
            "airframe.on_ground": True,
            "controls.parking_brake_ratio": 0.0,
            "engine.running": True,
            "engine.rpm": 1200.0,
        }
    )
    step = machine.step(snapshot, controller, 0.1)
    assert step.phase is MissionPhaseState.TOUCHDOWN
    assert step.guidance.target_heading_deg > config.runway.magnetic_heading_deg
    assert step.control.yaw > 0.0


class _NoWriteGateway:
    def __init__(self, manager_id: str) -> None:
        self.manager_id = manager_id
        self.writes = 0

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        return tuple((0.0,) for _ in datarefs)

    async def write_controls(self, permit: object, output: object) -> None:
        del permit, output
        self.writes += 1

    async def write_dataref(self, permit: object, dataref: str, values: tuple[float, ...]) -> None:
        del permit, dataref, values
        self.writes += 1


@pytest.mark.asyncio
async def test_g14_live_gate_blocks_before_any_write(tmp_path: Path) -> None:
    authority = FlightControlAuthorityManager()
    gateway = _NoWriteGateway(authority.manager_id)

    async def reader() -> AircraftStateSnapshot:
        return _snapshot()

    executor = FullMissionExecutor(
        _config(),
        "G14",
        authority,
        gateway,
        reader,
        JsonlMissionAudit(tmp_path / "audit.jsonl"),
    )
    with pytest.raises(PermissionError, match="staged live validation"):
        await executor.run(
            _authorization(),
            _scene(),
            fingerprint_matches=True,
            prerequisite_g12_passed=True,
            prerequisite_g13_passed=True,
        )
    assert gateway.writes == 0
    assert not (tmp_path / "audit.jsonl").exists()


def test_route_distance_helper_accepts_typed_waypoint() -> None:
    config = _config()
    machine = FullMissionStateMachine(config)
    waypoint = MissionWaypoint(
        waypoint_id="same",
        latitude_deg=config.runway.threshold_lat_deg,
        longitude_deg=config.runway.threshold_lon_deg,
        altitude_ft=config.runway.elevation_ft,
        target_airspeed_kt=65.0,
    )
    assert machine._distance_to(_snapshot(), waypoint) == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_dataref_permit_is_one_time_and_capability_bound() -> None:
    authority = FlightControlAuthorityManager()
    authority.request_lease(_authorization(), "G12", ttl_s=1.0, max_writes=2)
    permit = authority.issue_dataref_permit("sim/test/value", (0.5,))
    sent: list[bytes] = []
    gateway = ControlledFlightXpcGateway(authority.manager_id)
    gateway._write_packet_sync = sent.append  # type: ignore[method-assign]
    await gateway.write_dataref(permit, "sim/test/value", (0.5,))
    assert sent and sent[0].startswith(b"DREF\x00")
    with pytest.raises(PermissionError, match="already been consumed"):
        await gateway.write_dataref(permit, "sim/test/value", (0.5,))
    other = authority.issue_dataref_permit("sim/test/other", (1.0,))
    with pytest.raises(PermissionError, match="does not match"):
        await gateway.write_dataref(other, "sim/test/value", (1.0,))


def test_flight_lease_can_only_renew_same_authorized_session() -> None:
    authority = FlightControlAuthorityManager()
    authorization = _authorization()
    first = authority.request_lease(authorization, "G12", ttl_s=1.0, max_writes=1)
    renewed = authority.renew_lease(authorization, "G12", ttl_s=2.0, max_writes=2)
    assert renewed.lease_id != first.lease_id
    assert authority.state is FlightAuthorityState.ACTIVE
    other = _authorization("20260825-200001")
    with pytest.raises(PermissionError, match="does not match"):
        authority.renew_lease(other, "G12", ttl_s=2.0, max_writes=2)
    assert authority.state is FlightAuthorityState.REVOKED


class _AdaptiveGateway:
    def __init__(self, manager_id: str) -> None:
        self.manager_id = manager_id
        self.controls = (0.0, 0.0, 0.0, 0.0)
        self.datarefs: dict[str, float] = {}
        self.commands: list[tuple[str, str]] = []
        self.writes = 0

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        if datarefs and datarefs[0] == "sim/joystick/yoke_pitch_ratio":
            return tuple((value,) for value in self.controls)
        return tuple((self.datarefs.get(dataref, 0.0),) for dataref in datarefs)

    async def write_controls(self, permit: Any, output: Any) -> None:
        values = (
            float(output.pitch),
            float(output.roll),
            float(output.yaw),
            0.0 if output.throttle is None else float(output.throttle),
        )
        permit.consume(values, self.manager_id)
        self.controls = values
        self.writes += 1

    async def write_dataref(self, permit: Any, dataref: str, values: tuple[float, ...]) -> None:
        permit.consume(dataref, values, self.manager_id)
        self.datarefs[dataref] = values[0]
        self.writes += 1

    async def write_command(self, permit: Any, command: str, operation: str) -> None:
        permit.consume(command, operation, self.manager_id)
        self.commands.append((command, operation))
        self.writes += 1
        if command == "sim/starters/engage_starter_1" and operation == "end":
            self.datarefs["sim/cockpit2/engine/actuators/ignition_key"] = 3.0


class _AdaptiveReader:
    DREF_SIGNALS = {
        "sim/cockpit2/electrical/battery_on": "electrical.master",
        "sim/cockpit2/switches/beacon_on": "lighting.beacon",
        "sim/cockpit2/switches/avionics_power_on": "avionics.master",
        "sim/cockpit2/switches/strobe_lights_on": "lighting.strobe",
        "sim/cockpit2/switches/landing_lights_on": "lighting.landing",
        "sim/cockpit2/engine/actuators/mixture_ratio": "engine.mixture_ratio",
        "sim/cockpit2/engine/actuators/fuel_pump_on": "engine.fuel_pump",
        "sim/cockpit2/engine/actuators/throttle_ratio": "engine.throttle_ratio",
        "sim/cockpit2/engine/actuators/ignition_key": "ignition.key_position",
        "sim/cockpit/engine/fuel_tank_selector": "fuel.selector_position",
        "sim/cockpit2/gauges/actuators/barometer_setting_in_hg_pilot": "instruments.barometer_inhg",
        "sim/cockpit2/controls/flap_ratio": "wing.flap_ratio",
        "sim/cockpit2/controls/elevator_trim": "controls.elevator_trim_ratio",
        "sim/cockpit2/controls/parking_brake_ratio": "controls.parking_brake_ratio",
        "sim/time/paused": "simulator.paused",
    }

    def __init__(self, config: FullMissionConfig, gateway: _AdaptiveGateway) -> None:
        self.config = config
        self.gateway = gateway
        self.executor: FullMissionExecutor | None = None
        self.sequence = 0
        self.phase_calls: dict[MissionPhaseState, int] = {}
        self.force_go_around = False

    async def __call__(self) -> AircraftStateSnapshot:
        self.sequence += 1
        phase = (
            MissionPhaseState.COLD_DARK if self.executor is None else self.executor.machine.phase
        )
        count = self.phase_calls.get(phase, 0) + 1
        self.phase_calls[phase] = count
        values = _signals(**{"simulator.paused": False})
        for dataref, value in self.gateway.datarefs.items():
            signal = self.DREF_SIGNALS.get(dataref)
            if signal is not None:
                if signal == "ignition.key_position" and value == 4.0:
                    values[signal] = 3.0
                else:
                    values[signal] = (
                        bool(value)
                        if signal
                        in {
                            "electrical.master",
                            "avionics.master",
                            "lighting.beacon",
                            "lighting.strobe",
                            "lighting.landing",
                            "engine.fuel_pump",
                            "simulator.paused",
                        }
                        else value
                    )
        running = phase not in {
            MissionPhaseState.COLD_DARK,
            MissionPhaseState.PREFLIGHT,
            MissionPhaseState.COMPLETE,
        }
        if phase is MissionPhaseState.SHUTDOWN:
            running = False
        phase_rpm = 900.0
        if phase in {
            MissionPhaseState.CLIMB,
            MissionPhaseState.LEVEL_OFF,
            MissionPhaseState.CRUISE,
            MissionPhaseState.RETURN,
            MissionPhaseState.DESCENT,
        }:
            phase_rpm = 2400.0
        elif (
            float(self.gateway.datarefs.get("sim/cockpit2/engine/actuators/throttle_ratio", 0.0))
            >= 0.4
        ):
            phase_rpm = 1700.0
        values.update(
            {
                "engine.running": running,
                "engine.rpm": phase_rpm if running else 0.0,
                "engine.oil_pressure_psi": 60.0 if running else 0.0,
            }
        )
        if phase is MissionPhaseState.TAKEOFF_ROLL:
            values.update({"airspeed.indicated_kt": 55.0})
        elif phase is MissionPhaseState.ROTATE:
            values.update(
                {
                    "airframe.on_ground": False,
                    "controls.parking_brake_ratio": 0.0,
                    "airspeed.indicated_kt": 75.0,
                    "altitude.agl_ft": 20.0,
                    "vertical_speed.fpm": 700.0,
                }
            )
        elif phase is MissionPhaseState.INITIAL_CLIMB:
            values.update(
                {
                    "airframe.on_ground": False,
                    "controls.parking_brake_ratio": 0.0,
                    "airspeed.indicated_kt": 75.0,
                    "altitude.agl_ft": 150.0,
                    "vertical_speed.fpm": 700.0,
                }
            )
        elif phase is MissionPhaseState.CLIMB:
            values.update(
                {
                    "airframe.on_ground": False,
                    "controls.parking_brake_ratio": 0.0,
                    "airspeed.indicated_kt": 75.0,
                    "altitude.msl_ft": 4000.0,
                    "altitude.agl_ft": 2946.0,
                    "vertical_speed.fpm": 700.0,
                }
            )
        elif phase in {MissionPhaseState.LEVEL_OFF, MissionPhaseState.CRUISE}:
            values.update(
                {
                    "airframe.on_ground": False,
                    "controls.parking_brake_ratio": 0.0,
                    "airspeed.indicated_kt": 105.0,
                    "altitude.msl_ft": 4000.0,
                    "altitude.agl_ft": 2946.0,
                    "vertical_speed.fpm": 0.0,
                }
            )
        elif phase in {MissionPhaseState.RETURN, MissionPhaseState.DESCENT}:
            assert self.executor is not None
            index = min(
                self.executor.machine.route_index,
                len(self.config.route.waypoints) - 1,
            )
            waypoint = self.config.route.waypoints[index]
            values.update(
                {
                    "airframe.on_ground": False,
                    "controls.parking_brake_ratio": 0.0,
                    "position.latitude_deg": waypoint.latitude_deg,
                    "position.longitude_deg": waypoint.longitude_deg,
                    "airspeed.indicated_kt": waypoint.target_airspeed_kt,
                    "altitude.msl_ft": waypoint.altitude_ft,
                    "altitude.agl_ft": max(150.0, waypoint.altitude_ft - 1054.0),
                    "vertical_speed.fpm": -400.0,
                }
            )
        elif phase is MissionPhaseState.APPROACH:
            unstable = self.force_go_around
            along_m = -1500.0 if unstable or count == 1 else -100.0
            latitude, longitude = self.config.runway.from_runway_frame(along_m, 0.0)
            values.update(
                {
                    "airframe.on_ground": False,
                    "controls.parking_brake_ratio": 0.0,
                    "position.latitude_deg": latitude,
                    "position.longitude_deg": longitude,
                    "airspeed.indicated_kt": 80.0 if unstable else 65.0,
                    "altitude.msl_ft": 1454.0 if unstable or count == 1 else 1069.0,
                    "altitude.agl_ft": 400.0 if unstable or count == 1 else 15.0,
                    "vertical_speed.fpm": -1000.0 if unstable else -300.0,
                }
            )
        elif phase is MissionPhaseState.GO_AROUND:
            values.update(
                {
                    "airframe.on_ground": False,
                    "controls.parking_brake_ratio": 0.0,
                    "airspeed.indicated_kt": 75.0,
                    "altitude.agl_ft": 200.0,
                    "vertical_speed.fpm": 700.0,
                }
            )
        elif phase is MissionPhaseState.FLARE:
            values.update(
                {
                    "airframe.on_ground": True,
                    "controls.parking_brake_ratio": 0.0,
                    "airspeed.indicated_kt": 45.0,
                    "ground.speed_mps": 20.0,
                    "altitude.agl_ft": 0.0,
                }
            )
        elif phase is MissionPhaseState.TOUCHDOWN:
            values.update(
                {
                    "airframe.on_ground": True,
                    "controls.parking_brake_ratio": 0.0,
                    "airspeed.indicated_kt": 20.0,
                    "ground.speed_mps": 3.0,
                }
            )
        elif phase is MissionPhaseState.ROLLOUT:
            values.update(
                {
                    "airframe.on_ground": True,
                    "controls.parking_brake_ratio": 0.0,
                    "airspeed.indicated_kt": 0.0,
                    "ground.speed_mps": 0.2,
                }
            )
        elif phase in {
            MissionPhaseState.STOP,
            MissionPhaseState.AFTER_LANDING,
            MissionPhaseState.SHUTDOWN,
        }:
            values.update(
                {
                    "airframe.on_ground": True,
                    "controls.parking_brake_ratio": 1.0,
                    "airspeed.indicated_kt": 0.0,
                    "ground.speed_mps": 0.0,
                }
            )
        signals: dict[str, float | bool | str | list[float]] = values
        return AircraftStateSnapshot(
            timestamp=datetime.now(UTC),
            sequence=self.sequence,
            request_sequence=self.sequence,
            simulator_time_s=float(self.sequence),
            aircraft_id=AIRCRAFT_ID,
            aircraft_identity_token=AIRCRAFT_ID,
            signals=signals,
            source="fixture",
        )


async def _no_sleep(_: float) -> None:
    return None


@pytest.mark.asyncio
async def test_g12_executor_runs_to_paused_safe_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    config = _config()
    authority = FlightControlAuthorityManager()
    gateway = _AdaptiveGateway(authority.manager_id)
    reader = _AdaptiveReader(config, gateway)
    executor = FullMissionExecutor(
        config,
        "G12",
        authority,
        gateway,
        reader,
        JsonlMissionAudit(tmp_path / "g12.jsonl"),
        sample_hz=2.0,
    )
    reader.executor = executor
    result = await executor.run(
        _authorization(),
        _scene(),
        fingerprint_matches=True,
        maximum_steps=300,
    )
    assert result.status == "PASS"
    assert result.final_phase is MissionPhaseState.RETURN
    assert result.authority_released
    assert gateway.datarefs["sim/time/paused"] == 1.0
    assert result.control_writes > 60
    assert result.discrete_writes > 10
    assert "cognitive_cycle" in (tmp_path / "g12.jsonl").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_g12_discovery_mode_records_advisory_and_completes_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    config = _config()
    plans = []
    for plan in config.phase_actions:
        actions = tuple(
            action.model_copy(update={"verification_signal": "engine.rpm"})
            if action.action_id == "start.avionics_on"
            else action
            for action in plan.actions
        )
        plans.append(plan.model_copy(update={"actions": actions}))
    config = config.model_copy(update={"phase_actions": tuple(plans)})
    authority = FlightControlAuthorityManager()
    gateway = _AdaptiveGateway(authority.manager_id)
    reader = _AdaptiveReader(config, gateway)
    executor = FullMissionExecutor(
        config,
        "G12",
        authority,
        gateway,
        reader,
        JsonlMissionAudit(tmp_path / "g12-discovery.jsonl"),
        sample_hz=2.0,
    )
    reader.executor = executor
    result = await executor.run(
        _authorization(),
        _scene(),
        fingerprint_matches=True,
        continue_advisory_failures=True,
        maximum_steps=300,
    )
    assert result.status == "COMPLETED_WITH_DEVIATIONS"
    assert result.final_phase is MissionPhaseState.RETURN
    assert result.authority_released
    assert result.reasons and "start.avionics_on" in result.reasons[0]
    assert '"event_type":"deviation"' in (tmp_path / "g12-discovery.jsonl").read_text(
        encoding="utf-8"
    )


@pytest.mark.asyncio
async def test_g12_discovery_does_not_discard_flight_for_unavailable_endpoint_pause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)

    class IgnoredPauseGateway(_AdaptiveGateway):
        async def write_dataref(self, permit: Any, dataref: str, values: tuple[float, ...]) -> None:
            if dataref == "sim/time/paused":
                permit.consume(dataref, values, self.manager_id)
                self.writes += 1
                return
            await super().write_dataref(permit, dataref, values)

    config = _config()
    authority = FlightControlAuthorityManager()
    gateway = IgnoredPauseGateway(authority.manager_id)
    reader = _AdaptiveReader(config, gateway)
    executor = FullMissionExecutor(
        config,
        "G12",
        authority,
        gateway,
        reader,
        JsonlMissionAudit(tmp_path / "g12-unpausable-endpoint.jsonl"),
        sample_hz=2.0,
    )
    reader.executor = executor
    result = await executor.run(
        _authorization(),
        _scene(),
        fingerprint_matches=True,
        continue_advisory_failures=True,
        maximum_steps=300,
    )
    assert result.status == "COMPLETED_WITH_DEVIATIONS"
    assert result.final_phase is MissionPhaseState.RETURN
    assert result.authority_released
    assert gateway.controls == (0.0, 0.0, 0.0, 0.0)
    assert any("endpoint pause unavailable" in reason for reason in result.reasons)


@pytest.mark.asyncio
async def test_g12_full_chain_demo_continues_through_landing_and_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    config = _config()
    authority = FlightControlAuthorityManager()
    gateway = _AdaptiveGateway(authority.manager_id)
    reader = _AdaptiveReader(config, gateway)
    executor = FullMissionExecutor(
        config,
        "G12",
        authority,
        gateway,
        reader,
        JsonlMissionAudit(tmp_path / "g12-full-chain-demo.jsonl"),
        sample_hz=2.0,
    )
    reader.executor = executor
    result = await executor.run(
        _authorization(),
        _scene(),
        fingerprint_matches=True,
        continue_advisory_failures=True,
        continue_through_landing=True,
        maximum_steps=500,
    )
    assert result.status == "PASS"
    assert result.final_phase is MissionPhaseState.COMPLETE
    assert MissionPhaseState.RETURN in result.completed_phases
    assert MissionPhaseState.DESCENT in result.completed_phases
    assert MissionPhaseState.APPROACH in result.completed_phases
    assert MissionPhaseState.TOUCHDOWN in result.completed_phases
    assert MissionPhaseState.SHUTDOWN in result.completed_phases
    assert result.authority_released
    assert gateway.controls == (0.0, 0.0, 0.0, 0.0)


@pytest.mark.asyncio
async def test_full_mission_vision_observer_preserves_guidance_and_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    config = _config()
    visual = VisionTimingConfig.load(
        Path("configs/aircraft/xplane11.laminar.c172sp.steam/vision_timing.yaml")
    )
    outputs = []
    with MissionVisionRecorder(tmp_path / "vision", visual, "emma", provenance={}) as recorder:
        for mode in ("off", "emma"):
            authority = FlightControlAuthorityManager()
            gateway = _AdaptiveGateway(authority.manager_id)
            reader = _AdaptiveReader(config, gateway)
            audit = tmp_path / f"{mode}.jsonl"
            executor = FullMissionExecutor(
                config, "G12", authority, gateway, reader, JsonlMissionAudit(audit), sample_hz=2.0,
                vision_observer=recorder.record if mode == "emma" else None,
            )
            reader.executor = executor
            result = await executor.run(
                _authorization(), _scene(), fingerprint_matches=True,
                continue_advisory_failures=True, continue_through_landing=True, maximum_steps=500,
            )
            assert result.final_phase is MissionPhaseState.COMPLETE
            if mode == "emma":
                recorder.outcome = result
            records = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
            outputs.append([
                (row["phase"], row["target_values"],
                 (row["cognitive_trace"] or {}).get("guidance"))
                for row in records if row["event_type"] in {"cognitive_cycle", "control_write"}
            ])
    assert outputs[0] == outputs[1]
    capture = json.loads((tmp_path / "vision/capture.json").read_text(encoding="utf-8"))
    assert capture["result"]["final_phase"] == "COMPLETE"
    assert capture["dropped_frames"] == 0
    assert capture["capture_error"] is None
    assert '"phase":"ROLLOUT"' in (tmp_path / "vision/frames.jsonl").read_text()


@pytest.mark.asyncio
async def test_full_mission_behavior_capture_preserves_commands_and_links_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    config = _config()
    geometry = VisionTimingConfig.load(
        Path("configs/aircraft/xplane11.laminar.c172sp.steam/vision_timing.yaml")
    )

    class RecordingGateway(_AdaptiveGateway):
        def __init__(self, manager_id: str) -> None:
            super().__init__(manager_id)
            self.calls: list[tuple[Any, ...]] = []

        async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            self.calls.append(("read", datarefs))
            return await super().read_datarefs(datarefs)

        async def write_controls(self, permit: Any, output: Any) -> None:
            self.calls.append(("controls", output.pitch, output.roll, output.yaw, output.throttle))
            with behavior.transmission("continuous", "CTRL:0", self.calls[-1][1:]):
                await super().write_controls(permit, output)
                behavior.packet_sent()

        async def write_dataref(
            self, permit: Any, dataref: str, values: tuple[float, ...],
        ) -> None:
            self.calls.append(("dataref", dataref, values))
            with behavior.transmission("discrete", dataref, values):
                await super().write_dataref(permit, dataref, values)
                behavior.packet_sent()

        async def write_command(self, permit: Any, command: str, operation: str) -> None:
            self.calls.append(("command", command, operation))
            with behavior.transmission("discrete", command, None, operation):
                await super().write_command(permit, command, operation)
                behavior.packet_sent()

    class Reader(_AdaptiveReader):
        async def __call__(self) -> AircraftStateSnapshot:
            snapshot = await super().__call__()
            return snapshot.model_copy(update={"signals": {
                **snapshot.signals,
                "vision.ias_kt": 125.0,
                "vision.pitch_deg": snapshot.signals["attitude.pitch_deg"],
                "vision.heading_deg": snapshot.signals["navigation.heading_deg"],
            }})

    comparisons = []
    for mode in ("off", "on", "failed_disk"):
        run_dir = tmp_path / mode
        authority = FlightControlAuthorityManager()
        gateway = RecordingGateway(authority.manager_id)
        reader = Reader(config, gateway)
        behavior_recorder = behavior.capture(
            run_dir, "paired-mission", "G12:nominal", enabled=mode != "off", sample_hz=20,
        )
        vision = MissionVisionRecorder(run_dir / "vision", geometry, "emma", provenance={})
        audit = run_dir / "mission_audit.jsonl"
        executor = FullMissionExecutor(
            config, "G12", authority, gateway, reader, JsonlMissionAudit(audit),
            sample_hz=20, vision_observer=vision.record,
        )
        reader.executor = executor
        def unavailable_disk(recorder: behavior.BehaviorRecorder) -> None:
            recorder.directory.mkdir(parents=True)
            raise OSError("simulated disk failure")

        if mode == "failed_disk":
            monkeypatch.setattr(behavior.BehaviorRecorder, "_write_events", unavailable_disk)
        with behavior_recorder as capture, vision:
            result = await executor.run(
                _authorization(), _scene(), fingerprint_matches=True,
                continue_advisory_failures=True, continue_through_landing=True,
                maximum_steps=500,
            )
            behavior.annotation(run_status=result.status)
            vision.outcome = result
        assert result.final_phase is MissionPhaseState.COMPLETE
        records = [json.loads(row) for row in audit.read_text(encoding="utf-8").splitlines()]
        comparisons.append((result, gateway.calls, reader.sequence, [
            (row["event_type"], row["phase"], row["target_values"], row["actual_values"])
            for row in records
        ]))
        if capture is None:
            continue

        def table(name: str) -> list[dict[str, str]]:
            with (capture.directory / name).open(encoding="utf-8-sig", newline="") as stream:
                return list(csv.DictReader(stream))

        summary = json.loads((capture.directory / "summary.json").read_text(encoding="utf-8"))
        if mode == "failed_disk":
            assert summary["status"] == "incomplete"
            assert "simulated disk failure" in summary["writer_error"]
            continue
        assert summary["status"] == "complete"
        assert {row["name"] for row in table("tasks.csv")} >= {
            "COLD_DARK", "CLIMB", "RETURN", "APPROACH", "TOUCHDOWN", "SHUTDOWN", "COMPLETE",
        }
        continuous = table("continuous_controls.csv")
        assert len(continuous) == result.control_writes
        assert all(row["sent"] == "True" and row["readback_ns"] for row in continuous)
        discrete = table("discrete_actions.csv")
        holds = [row for row in discrete if row["hold_begin_ns"]]
        assert holds and any(row["hold_end_ns"] and row["readback_ns"] for row in holds)
        cognition = table("cognition.csv")
        judgments = [row for row in cognition if row["name"] == "vision.ias_judgment"]
        assert any(row["decision"] == "detected" for row in judgments)
        delivered = {
            row["request_id"]: row for row in cognition
            if row["name"] == "visual_observation" and row["status"] == "delivered"
        }
        for row in judgments:
            prior = delivered[row["request_id"]]
            assert prior["observed_sample_sequence"] == row["observed_sample_sequence"]
            assert prior["end_model_ms"] == row["start_model_ms"]
            if row["decision"]:
                assert float(row["duration_model_ms"]) == pytest.approx(50.0)
        decision_ids = {row["span_id"] for row in cognition if row["name"] == "mission.guidance"}
        assert all(row["decision_id"] in decision_ids for row in continuous
                   if row["origin"] == "digital_pilot")
    assert comparisons[0] == comparisons[1] == comparisons[2]


@pytest.mark.asyncio
async def test_hess_controls_full_chain_and_produces_complete_metrics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    config = _config()
    authority = FlightControlAuthorityManager()
    gateway = _AdaptiveGateway(authority.manager_id)
    reader = _AdaptiveReader(config, gateway)
    audit_path = tmp_path / "hess-full-chain.jsonl"
    executor = FullMissionExecutor(
        config,
        "G12",
        authority,
        gateway,
        reader,
        JsonlMissionAudit(audit_path),
        sample_hz=2.0,
        controller=_hess_mission_controller(live_write_approved=True),
    )
    reader.executor = executor

    result = await executor.run(
        _authorization(),
        _scene(),
        fingerprint_matches=True,
        continue_advisory_failures=True,
        continue_through_landing=True,
        maximum_steps=500,
    )
    metrics = write_mission_metrics(
        audit_path,
        config,
        tmp_path / "metrics",
        mission_status=result.status,
    )

    assert result.status == "PASS"
    assert result.final_phase is MissionPhaseState.COMPLETE
    assert metrics["control_model_ids"] == ["hess"]
    assert metrics["state_capture_completeness"] == 1.0
    assert metrics["full_flow_complete"] is True
    assert metrics["hess"]["samples"] == metrics["control_samples"]


@pytest.mark.asyncio
async def test_g13_landing_and_go_around_terminate_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    for case in ("landing", "go-around"):
        config = _config()
        authority = FlightControlAuthorityManager()
        gateway = _AdaptiveGateway(authority.manager_id)
        reader = _AdaptiveReader(config, gateway)
        reader.force_go_around = case == "go-around"
        executor = FullMissionExecutor(
            config,
            "G13",
            authority,
            gateway,
            reader,
            JsonlMissionAudit(tmp_path / f"g13-{case}.jsonl"),
            sample_hz=2.0,
        )
        reader.executor = executor
        result = await executor.run(
            _authorization(),
            _scene(),
            fingerprint_matches=True,
            prerequisite_g12_passed=True,
            maximum_steps=100,
        )
        assert result.status == "PASS"
        assert result.authority_released
        if case == "landing":
            assert result.final_phase is MissionPhaseState.COMPLETE
            assert "sim/time/paused" not in gateway.datarefs
        else:
            assert result.final_phase is MissionPhaseState.RETURN
            assert gateway.datarefs["sim/time/paused"] == 1.0


@pytest.mark.asyncio
async def test_g13_landing_debug_starts_at_final_without_gate_prerequisite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    config = _config()
    authority = FlightControlAuthorityManager()
    gateway = _AdaptiveGateway(authority.manager_id)
    reader = _AdaptiveReader(config, gateway)
    executor = FullMissionExecutor(
        config,
        "G13",
        authority,
        gateway,
        reader,
        JsonlMissionAudit(tmp_path / "g13-landing-debug.jsonl"),
        sample_hz=2.0,
    )
    reader.executor = executor
    result = await executor.run(
        _authorization(),
        _scene(),
        fingerprint_matches=True,
        prerequisite_g12_passed=False,
        continue_advisory_failures=True,
        landing_debug=True,
        maximum_steps=100,
    )
    assert result.status == "PASS"
    assert result.final_phase is MissionPhaseState.COMPLETE
    assert result.authority_released
    assert MissionPhaseState.DESCENT in result.completed_phases
    assert MissionPhaseState.APPROACH in result.completed_phases


@pytest.mark.asyncio
async def test_g14_live_validated_config_runs_uninterrupted_to_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    config = _config().model_copy(update={"validation_status": "live_validated"})
    authority = FlightControlAuthorityManager()
    gateway = _AdaptiveGateway(authority.manager_id)
    reader = _AdaptiveReader(config, gateway)
    executor = FullMissionExecutor(
        config,
        "G14",
        authority,
        gateway,
        reader,
        JsonlMissionAudit(tmp_path / "g14.jsonl"),
        sample_hz=2.0,
    )
    reader.executor = executor
    result = await executor.run(
        _authorization(),
        _scene(),
        fingerprint_matches=True,
        prerequisite_g12_passed=True,
        prerequisite_g13_passed=True,
        maximum_steps=400,
    )
    assert result.status == "PASS"
    assert result.final_phase is MissionPhaseState.COMPLETE
    assert result.authority_released
    assert "sim/time/paused" not in gateway.datarefs
    assert MissionPhaseState.CRUISE in result.completed_phases
    assert MissionPhaseState.APPROACH in result.completed_phases
    assert gateway.datarefs["sim/cockpit2/controls/left_brake_ratio"] == pytest.approx(0.6)
    assert gateway.datarefs["sim/cockpit2/controls/right_brake_ratio"] == pytest.approx(0.6)


def _executor_for_unit(
    tmp_path: Path,
    *,
    stage: str = "G12",
    gateway: _AdaptiveGateway | None = None,
    reader: Any = None,
    sample_hz: float = 10.0,
    controller: Any = None,
) -> tuple[FullMissionExecutor, FlightControlAuthorityManager, _AdaptiveGateway]:
    authority = FlightControlAuthorityManager()
    actual_gateway = gateway or _AdaptiveGateway(authority.manager_id)

    async def default_reader() -> AircraftStateSnapshot:
        return _snapshot()

    executor = FullMissionExecutor(
        _config(),
        stage,  # type: ignore[arg-type]
        authority,
        actual_gateway,
        default_reader if reader is None else reader,
        JsonlMissionAudit(tmp_path / "unit.jsonl"),
        sample_hz=sample_hz,
        controller=controller,
    )
    return executor, authority, actual_gateway


def test_executor_preserves_explicit_hess_controller_injection(tmp_path: Path) -> None:
    controller = _hess_mission_controller()

    executor, _, _ = _executor_for_unit(tmp_path, controller=controller)

    assert executor.controller is controller
    assert isinstance(_executor_for_unit(tmp_path)[0].controller, ClosedLoopMissionController)


def test_live_preflight_rejects_offline_only_hess_controller(tmp_path: Path) -> None:
    executor, _, _ = _executor_for_unit(
        tmp_path,
        controller=_hess_mission_controller(),
    )

    with pytest.raises(PermissionError, match="not approved for controlled flight writes"):
        executor._preflight_gate(
            _authorization(),
            _scene(),
            fingerprint_matches=True,
            prerequisite_g12_passed=False,
            prerequisite_g13_passed=False,
            telemetry_healthy=True,
            conflict_detected=False,
        )

    class ControllerSubclass(ClosedLoopMissionController):
        pass

    subclass_executor, _, _ = _executor_for_unit(
        tmp_path,
        controller=ControllerSubclass(_config()),
    )
    with pytest.raises(PermissionError, match="not approved for controlled flight writes"):
        subclass_executor._preflight_gate(
            _authorization(),
            _scene(),
            fingerprint_matches=True,
            prerequisite_g12_passed=False,
            prerequisite_g13_passed=False,
            telemetry_healthy=True,
            conflict_detected=False,
        )


def test_live_preflight_accepts_explicitly_calibrated_hess_controller(
    tmp_path: Path,
) -> None:
    executor, _, _ = _executor_for_unit(
        tmp_path,
        controller=_hess_mission_controller(live_write_approved=True),
    )

    executor._preflight_gate(
        _authorization(),
        _scene(),
        fingerprint_matches=True,
        prerequisite_g12_passed=False,
        prerequisite_g13_passed=False,
        telemetry_healthy=True,
        conflict_detected=False,
    )


def test_live_hess_composes_bounded_residual_over_reviewed_pitch_controller() -> None:
    manifest = HessModelManifest.load(Path("configs/control_models/hess/manifest.yaml"))
    controller = HessMissionController(
        _config(),
        manifest.resolve_parameters(
            profile_id="test-pilot",
            profile_version="1.0.0",
            skill_level="experienced",
        ),
        HessPitchMapping(pitch_gain_ratio_per_n=0.2, pitch_sign=1.0),
        live_write_approved=True,
        calibration_id="test-calibration",
        legacy_pitch_feedforward=True,
        hess_residual_limit=0.05,
    )

    step = FullMissionStateMachine(_config()).step(_snapshot(), controller, 0.1)

    assert abs(step.control.metadata["hess_pitch_residual"]) <= 0.05
    assert step.control.pitch == pytest.approx(
        step.control.metadata["legacy_pitch_feedforward"]
        + step.control.metadata["hess_pitch_residual"]
    )
    assert step.control.metadata["pitch_composition"] == (
        "legacy_feedforward_plus_hess_residual"
    )


def test_hess_residual_authority_ramps_and_exposes_saturation_diagnostics() -> None:
    manifest = HessModelManifest.load(Path("configs/control_models/hess/manifest.yaml"))
    controller = HessMissionController(
        _config(),
        manifest.resolve_parameters(
            profile_id="test-pilot",
            profile_version="1.0.0",
            skill_level="experienced",
        ),
        HessPitchMapping(pitch_gain_ratio_per_n=0.2, pitch_sign=1.0),
        live_write_approved=True,
        calibration_id="test-calibration",
        mission_control=HessMissionControlConfig(
            composition="residual_over_legacy",
            authority_fraction=0.20,
            authority_ramp_s=2.0,
            residual_pitch_limit=0.05,
            final_pitch_rate_limit_per_s=None,
            phase_authority_fractions={"CLIMB": 0.20},
        ),
    )
    guidance = MissionGuidance(
        phase=MissionPhaseState.CLIMB,
        target_heading_deg=74.0,
        target_airspeed_kt=70.0,
        target_altitude_ft=3000.0,
        target_pitch_deg=8.0,
        target_roll_deg=0.0,
        target_throttle=1.0,
        source_rule_id="mission.cykf08.climb",
    )

    first = controller.compute(guidance, _snapshot(), 0.1)
    second = controller.compute(
        guidance,
        _snapshot(sequence=2).model_copy(update={"simulator_time_s": 1.1}),
        0.1,
    )

    assert first.metadata["hess_scheduled_authority_fraction"] == pytest.approx(0.20)
    assert first.metadata["hess_applied_authority_fraction"] == pytest.approx(0.01)
    assert second.metadata["hess_applied_authority_fraction"] == pytest.approx(0.02)
    assert first.metadata["hess_pitch_residual"] == pytest.approx(
        first.metadata["hess_unscaled_pitch"] * 0.01
    )
    assert "hess_continuous_force_limit_s" in first.metadata
    assert "final_pitch_rate_limit_hit" in first.metadata


def test_hess_manifest_uses_conservative_live_authority_schedule() -> None:
    manifest = HessModelManifest.load(Path("configs/control_models/hess/manifest.yaml"))

    assert manifest.version == "1.3.0"
    assert manifest.mission_control.composition == "residual_over_legacy"
    assert manifest.mission_control.authority_fraction == pytest.approx(0.15)
    assert manifest.mission_control.final_pitch_acceleration_limit_per_s2 == pytest.approx(
        1.0
    )
    assert manifest.mission_control.phase_authority_fractions["FLARE"] < 0.10


def test_hess_final_pitch_has_bounded_acceleration_and_shared_reference() -> None:
    manifest = HessModelManifest.load(Path("configs/control_models/hess/manifest.yaml"))
    controller = HessMissionController(
        _config(),
        manifest.resolve_parameters(
            profile_id="test-pilot",
            profile_version="1.0.0",
            skill_level="experienced",
        ),
        HessPitchMapping(pitch_gain_ratio_per_n=0.2, pitch_sign=1.0),
        mission_control=manifest.mission_control,
    )
    steady = MissionGuidance(
        phase=MissionPhaseState.APPROACH,
        target_heading_deg=74.0,
        target_airspeed_kt=65.0,
        target_altitude_ft=1800.0,
        target_pitch_deg=0.0,
        target_roll_deg=0.0,
        target_throttle=0.45,
        source_rule_id="mission.cykf08.approach",
    )
    changed = steady.model_copy(update={"target_pitch_deg": 6.0})
    reversed_target = steady.model_copy(update={"target_pitch_deg": -4.0})

    first = controller.compute(steady, _snapshot(), 0.1)
    second_snapshot = _snapshot(sequence=2).model_copy(update={"simulator_time_s": 1.1})
    second = controller.compute(changed, second_snapshot, 0.1)
    outputs = [first, second]
    for sequence in range(3, 13):
        snapshot = _snapshot(sequence=sequence).model_copy(
            update={"simulator_time_s": 1.0 + (sequence - 1) * 0.1}
        )
        outputs.append(controller.compute(changed, snapshot, 0.1))
    for sequence in range(13, 25):
        snapshot = _snapshot(sequence=sequence).model_copy(
            update={"simulator_time_s": 1.0 + (sequence - 1) * 0.1}
        )
        outputs.append(controller.compute(reversed_target, snapshot, 0.1))

    assert second.metadata["legacy_pitch_reference_deg"] == pytest.approx(
        second.metadata["filtered_pitch_reference_deg"]
    )
    assert second.metadata["filtered_pitch_reference_deg"] < 6.0
    assert second.metadata["final_pitch_acceleration_limit_hit"] is True
    assert abs(second.metadata["final_pitch_acceleration_per_s2"]) <= 1.0 + 1.0e-12
    assert abs(second.pitch - first.pitch) <= 0.01 + 1.0e-12
    actual_rates = [
        (current.pitch - previous.pitch) / 0.1
        for previous, current in pairwise(outputs)
    ]
    actual_accelerations = [
        (current - previous) / 0.1
        for previous, current in pairwise([0.0, *actual_rates])
    ]
    assert max(abs(rate) for rate in actual_rates) <= 0.35 + 1.0e-12
    assert max(abs(value) for value in actual_accelerations) <= 1.0 + 1.0e-12
    for output, actual_rate, actual_acceleration in zip(
        outputs[1:], actual_rates, actual_accelerations, strict=True
    ):
        assert output.metadata["final_pitch_rate_per_s"] == pytest.approx(actual_rate)
        assert output.metadata["final_pitch_acceleration_per_s2"] == pytest.approx(
            actual_acceleration
        )


def test_live_hess_direct_pitch_does_not_add_the_legacy_pitch_loop() -> None:
    manifest = HessModelManifest.load(Path("configs/control_models/hess/manifest.yaml"))
    controller = HessMissionController(
        _config(),
        manifest.resolve_parameters(
            profile_id="test-pilot",
            profile_version="1.0.0",
            skill_level="experienced",
        ),
        HessPitchMapping(pitch_gain_ratio_per_n=0.2, pitch_sign=1.0),
        live_write_approved=True,
        calibration_id="test-calibration",
        legacy_pitch_feedforward=False,
    )

    step = FullMissionStateMachine(_config()).step(
        _snapshot(**{"attitude.pitch_deg": 1.0}), controller, 0.1
    )

    assert step.control.pitch == pytest.approx(step.control.metadata["hess_mapped_pitch"])
    assert step.control.metadata["pitch_composition"] == "hess_direct"
    assert step.control.pitch != pytest.approx(
        step.control.metadata["legacy_pitch_feedforward"]
        + step.control.metadata["hess_mapped_pitch"]
    )


def test_control_cycle_scheduler_compensates_for_processing_time() -> None:
    assert _remaining_cycle_sleep_s(0.1, started_s=10.0, now_s=10.024) == pytest.approx(
        0.076
    )
    assert _remaining_cycle_sleep_s(0.1, started_s=10.0, now_s=10.12) == 0.0
    assert _remaining_cycle_sleep_s(0.1, started_s=10.0, now_s=9.9) == pytest.approx(0.1)


def test_discrete_action_execution_cannot_call_continuous_controller() -> None:
    source = inspect.getsource(FullMissionExecutor._execute_action)

    assert "self.controller" not in source


@pytest.mark.asyncio
async def test_mission_abort_resets_injected_hess_state(tmp_path: Path) -> None:
    controller = _hess_mission_controller()
    executor, authority, _ = _executor_for_unit(tmp_path, controller=controller)
    snapshot = _snapshot()
    executor.machine.step(snapshot, controller, 0.1)
    assert controller.target_hold.current is not None
    authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=20)

    result = await executor._abort(
        snapshot,
        AbortMode.NEUTRALIZE_AND_RELEASE,
        ("operator emergency stop",),
    )

    assert result.authority_released
    assert controller.target_hold.current is None


def test_executor_constructor_and_preflight_rejection_branches(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="sample rate"):
        _executor_for_unit(tmp_path, sample_hz=1.0)
    authority = FlightControlAuthorityManager()
    wrong_gateway = _AdaptiveGateway("different-manager")

    async def reader() -> AircraftStateSnapshot:
        return _snapshot()

    with pytest.raises(ValueError, match="capability roots"):
        FullMissionExecutor(
            _config(),
            "G12",
            authority,
            wrong_gateway,
            reader,
            JsonlMissionAudit(tmp_path / "wrong.jsonl"),
        )
    executor, _, _ = _executor_for_unit(tmp_path, stage="G14")
    invalid = _authorization().model_copy(
        update={"standing_instruction": None, "aircraft_id": "wrong-aircraft"}
    )
    bad_scene = _scene().model_copy(update={"airport_icao": "CYYY", "runway_id": "99"})
    with pytest.raises(PermissionError) as error:
        executor._preflight_gate(
            invalid,
            bad_scene,
            fingerprint_matches=False,
            prerequisite_g12_passed=False,
            prerequisite_g13_passed=False,
            telemetry_healthy=False,
            conflict_detected=True,
        )
    message = str(error.value)
    assert "authorization is invalid" in message
    assert "mission aircraft" in message
    assert "scene is incomplete or changed" in message
    assert "not CYKF runway 08" in message
    assert "fingerprint changed" in message
    assert "telemetry is unavailable" in message
    assert "control conflict" in message
    assert "G12 prerequisite" in message
    assert "G13 prerequisite" in message


@pytest.mark.asyncio
async def test_executor_snapshot_and_state_fail_closed_branches(tmp_path: Path) -> None:
    async def invalid_reader() -> Any:
        return "not-a-snapshot"

    executor, _, _ = _executor_for_unit(tmp_path, reader=invalid_reader)
    with pytest.raises(TypeError, match="invalid value"):
        await executor._snapshot()
    authorization = _authorization()
    stale = _snapshot().model_copy(update={"timestamp": datetime.now(UTC) - timedelta(seconds=2)})
    with pytest.raises(RuntimeError, match="snapshot is stale"):
        executor._verify_snapshot(stale, authorization)
    wrong_aircraft = _snapshot().model_copy(update={"aircraft_id": "wrong"})
    with pytest.raises(RuntimeError, match="identity changed"):
        executor._verify_snapshot(wrong_aircraft, authorization)
    stale_signal = _snapshot().model_copy(update={"stale_signals": frozenset({"engine.rpm"})})
    with pytest.raises(RuntimeError, match="stale signals"):
        executor._verify_snapshot(stale_signal, authorization)
    missing_signals = {
        key: value for key, value in _snapshot().signals.items() if key != "pilot_input.pitch"
    }
    missing = _snapshot().model_copy(update={"signals": missing_signals})
    with pytest.raises(RuntimeError, match="physical control signal unavailable"):
        executor._verify_snapshot(missing, authorization)
    conflict = _snapshot().model_copy(
        update={"signals": {**_snapshot().signals, "pilot_input.roll": 0.1}}
    )
    executor._verify_snapshot(conflict, authorization)
    sustained_conflict = conflict.model_copy(update={"simulator_time_s": 1.21})
    with pytest.raises(RuntimeError, match="control conflict"):
        executor._verify_snapshot(sustained_conflict, authorization)
    executor._last_control_readback = (-0.08, 0.1, 0.03)
    commanded = _snapshot().model_copy(
        update={
            "signals": {
                **_snapshot().signals,
                "pilot_input.pitch": -0.08,
                "pilot_input.roll": 0.1,
                "pilot_input.yaw": 0.03,
            }
        }
    )
    executor._verify_snapshot(commanded, authorization)
    residual_conflict = commanded.model_copy(
        update={"signals": {**commanded.signals, "pilot_input.roll": 0.2}}
    )
    executor._verify_snapshot(residual_conflict, authorization)
    sustained_residual = residual_conflict.model_copy(update={"simulator_time_s": 1.21})
    with pytest.raises(RuntimeError, match="control conflict"):
        executor._verify_snapshot(sustained_residual, authorization)


@pytest.mark.asyncio
async def test_action_control_pause_and_abort_readback_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    config = _config()
    action = config.actions_for(MissionPhaseState.ENGINE_START)[0]

    async def missing_action_reader() -> AircraftStateSnapshot:
        snapshot = _snapshot()
        signals = {
            key: value
            for key, value in snapshot.signals.items()
            if key != action.verification_signal
        }
        return snapshot.model_copy(update={"signals": signals})

    executor, authority, _ = _executor_for_unit(tmp_path, reader=missing_action_reader)
    authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=20)
    with pytest.raises(RuntimeError, match="readback unavailable"):
        await executor._execute_action(action, _snapshot())

    async def mismatch_action_reader() -> AircraftStateSnapshot:
        return _snapshot(**{action.verification_signal: False})

    executor, authority, _ = _executor_for_unit(tmp_path, reader=mismatch_action_reader)
    authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=20)
    with pytest.raises(RuntimeError, match="readback mismatch"):
        await executor._execute_action(action, _snapshot())

    crank = next(
        item
        for item in config.actions_for(MissionPhaseState.ENGINE_START)
        if item.action_id == "start.crank_and_advance_mixture"
    )

    async def successful_spring_return() -> AircraftStateSnapshot:
        return _snapshot(
            **{
                crank.verification_signal: 3.0,
                "engine.mixture_ratio": 1.0,
                "engine.rpm": 650.0,
                "engine.running": True,
            }
        )

    executor, authority, _ = _executor_for_unit(tmp_path, reader=successful_spring_return)
    authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=100)
    await executor._execute_action(crank, _snapshot())
    assert executor.discrete_writes == 3

    async def failed_start_outcome() -> AircraftStateSnapshot:
        return _snapshot(
            **{
                crank.verification_signal: 3.0,
                "engine.mixture_ratio": 1.0,
                "engine.rpm": 0.0,
            }
        )

    executor, authority, _ = _executor_for_unit(tmp_path, reader=failed_start_outcome)
    authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=100)
    with pytest.raises(RuntimeError, match="outcome failed"):
        await executor._execute_action(crank, _snapshot())

    async def failed_hold_transition() -> AircraftStateSnapshot:
        return _snapshot(
            **{
                crank.verification_signal: 3.0,
                "engine.mixture_ratio": 0.0,
                "engine.rpm": 0.0,
            }
        )

    executor, authority, gateway = _executor_for_unit(tmp_path, reader=failed_hold_transition)
    authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=100)
    with pytest.raises(RuntimeError, match="Hold transition readback mismatch"):
        await executor._execute_action(crank, _snapshot())
    assert gateway.commands == [
        ("sim/starters/engage_starter_1", "begin"),
        ("sim/starters/engage_starter_1", "end"),
    ]

    conflict_reads = 0

    async def hold_conflict() -> AircraftStateSnapshot:
        nonlocal conflict_reads
        conflict_reads += 1
        return _snapshot(
            sequence=conflict_reads,
            **{
                "pilot_input.roll": 0.2,
                crank.verification_signal: 3.0,
                "engine.mixture_ratio": 1.0,
                "engine.rpm": 650.0,
                "engine.running": True,
            },
        )

    executor, authority, gateway = _executor_for_unit(tmp_path, reader=hold_conflict)
    authorization = _authorization()
    authority.request_lease(authorization, "G12", ttl_s=10.0, max_writes=100)
    with pytest.raises(RuntimeError, match="control conflict"):
        await executor._execute_action(crank, _snapshot(), authorization)
    assert gateway.commands == [
        ("sim/starters/engage_starter_1", "begin"),
        ("sim/starters/engage_starter_1", "end"),
    ]

    class BadReadbackGateway(_AdaptiveGateway):
        def __init__(self, manager_id: str, rows: tuple[tuple[float, ...], ...]) -> None:
            super().__init__(manager_id)
            self.rows = rows

        async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            del datarefs
            return self.rows

    async def snapshot_reader() -> AircraftStateSnapshot:
        return _snapshot()

    for rows, message in (
        (((0.0,),), "incomplete"),
        (((float("nan"),), (0.0,), (0.0,), (0.0,)), "non-finite"),
        (((0.9,), (0.0,), (0.0,), (0.0,)), "did not match"),
    ):
        authority = FlightControlAuthorityManager()
        gateway = BadReadbackGateway(authority.manager_id, rows)
        executor = FullMissionExecutor(
            config,
            "G12",
            authority,
            gateway,
            snapshot_reader,
            JsonlMissionAudit(tmp_path / f"bad-{message}.jsonl"),
        )
        authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=20)
        with pytest.raises(RuntimeError, match=message):
            await executor._write_control(
                ClosedLoopMissionController(config).compute(
                    FullMissionStateMachine(config)._guidance(_snapshot()), _snapshot(), 0.1
                ),
                _snapshot(),
            )

    executor, authority, gateway = _executor_for_unit(tmp_path)
    authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=20)
    with pytest.raises(RuntimeError, match="pause did not read back"):
        await executor._pause_simulator(_snapshot())
    gateway.datarefs["sim/cockpit2/controls/parking_brake_ratio"] = 0.0
    result = await executor._abort(_snapshot(), AbortMode.GO_AROUND, ("test abort",))
    assert result.status == "GO_AROUND"
    assert result.authority_released

    authority = FlightControlAuthorityManager()
    gateway = _AdaptiveGateway(authority.manager_id)

    async def airborne_reader() -> AircraftStateSnapshot:
        return _snapshot(
            **{
                "airframe.on_ground": False,
                "simulator.paused": bool(gateway.datarefs.get("sim/time/paused", 0.0)),
            }
        )

    executor = FullMissionExecutor(
        config,
        "G12",
        authority,
        gateway,
        airborne_reader,
        JsonlMissionAudit(tmp_path / "airborne-abort.jsonl"),
    )
    authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=20)
    airborne_result = await executor._abort(
        await airborne_reader(), AbortMode.NEUTRALIZE_AND_RELEASE, ("airborne fault",)
    )
    assert airborne_result.authority_released
    assert gateway.datarefs["sim/time/paused"] == 1.0

    class IgnoredPauseGateway(_AdaptiveGateway):
        async def write_dataref(self, permit: Any, dataref: str, values: tuple[float, ...]) -> None:
            permit.consume(dataref, values, self.manager_id)
            self.writes += 1
            if dataref != "sim/time/paused":
                self.datarefs[dataref] = values[0]

    authority = FlightControlAuthorityManager()
    ignored_pause_gateway = IgnoredPauseGateway(authority.manager_id)

    async def unpausable_airborne_reader() -> AircraftStateSnapshot:
        return _snapshot(**{"airframe.on_ground": False, "simulator.paused": False})

    executor = FullMissionExecutor(
        config,
        "G12",
        authority,
        ignored_pause_gateway,
        unpausable_airborne_reader,
        JsonlMissionAudit(tmp_path / "unpausable-airborne-abort.jsonl"),
    )
    authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=20)
    unpausable_result = await executor._abort(
        await unpausable_airborne_reader(),
        AbortMode.NEUTRALIZE_AND_RELEASE,
        ("airborne fault",),
    )
    assert unpausable_result.authority_released
    assert any("pause cleanup failed" in reason for reason in unpausable_result.reasons)
    assert ignored_pause_gateway.controls == (0.0, 0.0, 0.0, 0.0)


@pytest.mark.asyncio
async def test_executor_timeout_exception_and_renewal_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    config = _config()
    authority = FlightControlAuthorityManager()
    gateway = _AdaptiveGateway(authority.manager_id)
    reader = _AdaptiveReader(config, gateway)
    executor = FullMissionExecutor(
        config,
        "G12",
        authority,
        gateway,
        reader,
        JsonlMissionAudit(tmp_path / "timeout.jsonl"),
        sample_hz=2.0,
    )
    reader.executor = executor
    timeout_result = await executor.run(
        _authorization(), _scene(), fingerprint_matches=True, maximum_steps=1
    )
    assert timeout_result.status == "ABORTED"
    assert "maximum step" in timeout_result.reasons[0]

    authority = FlightControlAuthorityManager()
    gateway = _AdaptiveGateway(authority.manager_id)
    reader = _AdaptiveReader(config, gateway)
    executor = FullMissionExecutor(
        config,
        "G12",
        authority,
        gateway,
        reader,
        JsonlMissionAudit(tmp_path / "renew.jsonl"),
        sample_hz=2.0,
    )
    reader.executor = executor
    monkeypatch.setattr(
        FlightControlAuthorityManager,
        "lease_remaining_s",
        property(lambda self: 0.0),
    )
    renewed_result = await executor.run(
        _authorization(), _scene(), fingerprint_matches=True, maximum_steps=300
    )
    assert renewed_result.status == "PASS"
    assert '"event_type":"renewal"' in (tmp_path / "renew.jsonl").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_executor_discontinuous_time_and_takeoff_failure_abort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)

    async def constant_time_reader() -> AircraftStateSnapshot:
        return _snapshot(
            sequence=1,
            **{
                "engine.running": True,
                "engine.rpm": 2400.0,
                "engine.mixture_ratio": 0.85,
            },
        )

    executor, _, _ = _executor_for_unit(tmp_path, reader=constant_time_reader)
    executor.machine.start_at(MissionPhaseState.CRUISE)
    discontinuous = await executor.run(
        _authorization(), _scene(), fingerprint_matches=True, maximum_steps=3
    )
    assert discontinuous.status == "ABORTED"
    assert "Simulator time did not advance" in discontinuous.reasons[0]

    async def stopped_engine_reader() -> AircraftStateSnapshot:
        return _snapshot()

    executor, _, _ = _executor_for_unit(tmp_path, reader=stopped_engine_reader)
    executor.machine.start_at(MissionPhaseState.TAKEOFF_ROLL)
    rejected = await executor.run(
        _authorization(), _scene(), fingerprint_matches=True, maximum_steps=3
    )
    assert rejected.status == "ABORTED"
    assert rejected.reasons == ("engine stopped during takeoff roll",)


@pytest.mark.asyncio
async def test_executor_operator_cancel_and_abort_brake_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("digital_pilot.mission_execution.asyncio.sleep", _no_sleep)
    calls = 0

    async def cancelled_reader() -> AircraftStateSnapshot:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise asyncio.CancelledError
        return _snapshot()

    executor, _, _ = _executor_for_unit(tmp_path, reader=cancelled_reader)
    cancelled = await executor.run(
        _authorization(), _scene(), fingerprint_matches=True, maximum_steps=3
    )
    assert cancelled.status == "ABORTED"
    assert cancelled.reasons == ("operator emergency stop",)

    async def brake_failure_reader() -> AircraftStateSnapshot:
        return _snapshot(**{"controls.parking_brake_ratio": 0.0})

    executor, authority, _ = _executor_for_unit(tmp_path, reader=brake_failure_reader)
    authority.request_lease(_authorization(), "G12", ttl_s=10.0, max_writes=20)
    failed_cleanup = await executor._abort(_snapshot(), AbortMode.HOLD_BRAKES, ("forced",))
    assert failed_cleanup.authority_released
    assert any("parking-brake readback failed" in reason for reason in failed_cleanup.reasons)
