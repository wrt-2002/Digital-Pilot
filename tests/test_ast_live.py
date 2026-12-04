"""Regression coverage for the C172 IAS boundary and the staged AST write protocol."""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest

from digital_pilot.ast_approach import (
    SCENARIOS,
    WIND_DIRECTION,
    WIND_GUST,
    WIND_SPEED,
    approach_commands,
    approach_path_agl_ft,
    prepare_approach,
)
from digital_pilot.ast_live import (
    BRAKE,
    CONTROLS,
    OBSERVATIONS,
    PAUSE,
    PAUSE_TOGGLE,
    SERVOS,
    SURFACES,
    AstAuthorization,
    AstExercise,
    approved_envelope,
    initial_climb_bank_reference,
    load_controller,
    load_mission,
)
from digital_pilot.control.c172_ias import (
    AIR_DATA_FAULTS,
    C172_STEAM_ID,
    C172_STEAM_TOKEN,
    IAS,
    IAS_OVERRIDE,
    PILOT_CAS,
    ast_control_ias,
)
from digital_pilot.control.tactical_scheduler import TacticalModeAndAttentionScheduler
from digital_pilot.flight_control import (
    PLANEPATH_OVERRIDE_DATAREF,
    FlightCommandPermit,
    FlightControlAuthorityManager,
    FlightDatarefPermit,
    FlightWritePermit,
    control_values,
)
from digital_pilot.full_mission import MissionGuidance, MissionPhaseState
from digital_pilot.provenance import FlightSceneBaseline
from digital_pilot.types import AircraftStateSnapshot, ControlOutput

ROOT = Path(__file__).resolve().parents[1]


def sample(**overrides: float | bool) -> AircraftStateSnapshot:
    return AircraftStateSnapshot(
        aircraft_id=C172_STEAM_ID,
        aircraft_identity_token=C172_STEAM_TOKEN,
        source="fixture",
        sequence=1,
        signals={
            IAS: -21.0,
            PILOT_CAS: 0.0,
            IAS_OVERRIDE: 1.0,
            "airframe.on_ground": True,
            "simulator.paused": False,
            **dict.fromkeys(AIR_DATA_FAULTS, 0.0),
            **overrides,
        },
    )


def test_actual_laminar_negative_ias_only_normalizes_in_corroborated_ground_window() -> None:
    initial = sample()
    assert ast_control_ias(initial, ground_takeoff=True) == 0.0
    assert initial.signals[IAS] == -21.0
    assert ast_control_ias(sample(**{PILOT_CAS: 10.0, IAS: -8.0}), ground_takeoff=True) == 0.0
    assert ast_control_ias(sample(**{IAS: 50.0}), ground_takeoff=False) == 50.0
    for snapshot in (
        sample(**{"airframe.on_ground": False}),
        sample(**{PILOT_CAS: 10.0}),
        sample(**{"airspeed.pitot_blockage": 6.0}),
        initial.model_copy(update={"stale_signals": frozenset({PILOT_CAS})}),
    ):
        with pytest.raises(ValueError):
            ast_control_ias(snapshot, ground_takeoff=True)
    with pytest.raises(ValueError):
        ast_control_ias(initial, ground_takeoff=False)


def authorize() -> AstAuthorization:
    scene = FlightSceneBaseline(
        simulator_desktop_only=True,
        aircraft_id=C172_STEAM_ID,
        airport_icao="CYKF",
        runway_id="26",
        checkpoint_id="test",
        scenario_id="AST_1A",
        scenario_version="1.0.0",
        weather_profile_id="calm",
        payload_profile_id="test",
        center_of_gravity_profile_id="test",
        failure_profile_id="none",
        multiplayer_disabled=True,
        external_systems_disconnected=True,
        no_control_conflict=True,
        emergency_stop_ready=True,
        operator_monitoring=True,
        emergency_stop_method="fixture",
    )
    authorization = AstAuthorization(
        run_id="AST-LIVE-20261202-T1",
        operation="1A",
        received_at=datetime.now(UTC),
        basis="explicit_current_message",
        scene=scene,
        aircraft_id=C172_STEAM_ID,
    )
    return authorization.model_copy(update={"exact_text": authorization.expected_text})


class Bench:
    def __init__(self, authority: FlightControlAuthorityManager, *, mismatch: bool) -> None:
        self.manager_id = authority.manager_id
        self.controls = (0.0, 0.0, 0.0, 0.0)
        self.brake = 1.0
        self.paused = 0.0
        self.pause_commands = 0
        self.planepath = (0.0,) * 20
        self.mismatch = mismatch
        self.sequence = 0
        self.writes: list[tuple[float, ...]] = []
        self.mission = load_mission(ROOT)

    async def write_controls(self, permit: FlightWritePermit, output: ControlOutput) -> None:
        self.controls = control_values(output)
        permit.consume(self.controls, self.manager_id)
        self.writes.append(self.controls)

    async def write_dataref(
        self,
        permit: FlightDatarefPermit,
        dataref: str,
        values: tuple[float, ...],
    ) -> None:
        permit.consume(dataref, values, self.manager_id)
        if dataref == BRAKE:
            self.brake = values[0]
        elif dataref == PLANEPATH_OVERRIDE_DATAREF:
            self.planepath = values
        else:
            raise AssertionError("Attempt to write a read-only DataRef")

    async def write_command(
        self,
        permit: FlightCommandPermit,
        command: str,
        operation: Literal["once", "begin", "end"],
    ) -> None:
        permit.consume(command, operation, self.manager_id)
        assert command == PAUSE_TOGGLE and operation == "once"
        self.pause_commands += 1
        self.paused = 1.0 - self.paused

    async def read_datarefs(self, refs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        pitch, roll, yaw, throttle = self.controls
        if self.mismatch and self.brake == 0 and not self.paused:
            pitch += 0.2
        mapping = {
            SURFACES["pitch"]: (pitch * -20.0,) * 32,
            SURFACES["roll"]: (roll * 20.0, roll * -20.0) * 16,
            SURFACES["yaw"]: (yaw * 20.0,) * 32,
            SURFACES["rpm"]: (600.0 + throttle * 800.0,),
            **dict(zip(CONTROLS.values(), ((pitch,), (roll,), (yaw,), (throttle,)), strict=True)),
            PAUSE: (self.paused,),
            BRAKE: (self.brake,),
            SERVOS: (0.0,),
            PLANEPATH_OVERRIDE_DATAREF: self.planepath,
        }
        return tuple(mapping[ref] for ref in refs)

    async def snapshot(self) -> AircraftStateSnapshot:
        self.sequence += 1
        stage = 0 if self.brake >= 0.95 else len(self.writes)
        raw_ias = -21.0 if stage < 2 else 60.0
        ground = stage < 4
        runway = self.mission.runway
        latitude, longitude = runway.from_runway_frame(25 + stage, 0)
        pitch, roll, yaw, throttle = self.controls
        fixture = sample(
            **{
                IAS: raw_ias,
                PILOT_CAS: 0.0 if raw_ias < 0 else 64.0,
                "simulator.paused": bool(self.paused),
                "simulator.time_s": self.sequence * 0.1,
                "automation.autopilot_engaged": False,
                **dict.fromkeys((key for key in OBSERVATIONS if key.startswith("ast.")), 0.0),
                "simulator.planepath_override": self.planepath[0],
                "engine.running": True,
                "position.latitude_deg": latitude,
                "position.longitude_deg": longitude,
                "navigation.heading_true_deg": runway.true_heading_deg,
                "navigation.heading_deg": runway.magnetic_heading_deg,
                "airframe.on_ground": ground,
                "controls.parking_brake_ratio": self.brake,
                "ground.speed_mps": 0.0,
                "velocity.local_x_mps": 0.0,
                "velocity.local_z_mps": 0.0,
                "wing.flap_ratio": 0.0,
                "pilot_input.pitch": pitch,
                "pilot_input.roll": roll,
                "pilot_input.yaw": yaw,
                "engine.throttle_ratio": throttle,
                "altitude.agl_ft": 0.0 if ground else 155.0,
                "attitude.pitch_deg": 0.0 if ground else 7.0,
                "attitude.roll_deg": 0.0,
                "vertical_speed.fpm": 0.0 if ground else 300.0,
                "rates.roll_deg_s": 0.0,
                "rates.yaw_deg_s": 0.0,
                "aero.sideslip_deg": 0.0,
                "airspeed.true_kt": 61.0 if not ground else 0.0,
            }
        )
        return fixture.model_copy(
            update={
                "sequence": self.sequence,
                "request_sequence": self.sequence,
                "simulator_time_s": self.sequence * 0.1,
            }
        )


class IndependentReader:
    def __init__(self, bench: Bench) -> None:
        self.bench = bench

    async def read_datarefs(self, refs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        return await self.bench.read_datarefs(refs)


def test_2a_intercept_commands_left_bank_for_a_right_of_runway_offset() -> None:
    mission = load_mission(ROOT)
    scenario = SCENARIOS["2A"]
    snapshot = sample(
        **{
            IAS: scenario.initial_ias_kt,
            "altitude.msl_ft": (
                mission.runway.elevation_ft
                + approach_path_agl_ft(scenario.initial_along_m)
                + scenario.initial_glide_offset_ft
            ),
            "ground.speed_mps": 35.0,
            "vertical_speed.fpm": -350.0,
            "velocity.local_x_mps": 0.0,
            "velocity.local_z_mps": 0.0,
        }
    )
    _, bank, glide_error = approach_commands(
        mission, snapshot, scenario.initial_along_m, scenario.initial_cross_m
    )
    assert bank < 0 and glide_error == pytest.approx(-120.0)


def test_2a_mismatched_native_preset_leaves_scene_untouched() -> None:
    class StaleCrosswindBench(Bench):
        async def read_datarefs(self, refs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            weather = {
                "sim/weather/use_real_weather_bool": (0.0,),
                WIND_SPEED: (9.0,),
                WIND_DIRECTION: (335.0,),
                WIND_GUST: (2.0,),
            }
            if WIND_SPEED in refs:
                return tuple(weather[ref] for ref in refs)
            return await super().read_datarefs(refs)

    async def exercise() -> None:
        authority = FlightControlAuthorityManager()
        bench = StaleCrosswindBench(authority, mismatch=False)
        bench.paused = 1.0
        ast = AstExercise(
            bench.mission,
            load_controller(ROOT),
            authority,
            bench,
            IndependentReader(bench),
            bench.snapshot,
            lambda _: None,
            "fixture",
        )
        with pytest.raises(RuntimeError, match="native weather profile did not read back"):
            await prepare_approach(ast, SCENARIOS["2A"])
        assert bench.paused == bench.brake == 1.0
        assert bench.writes == []
        assert bench.planepath == (0.0,) * 20

    asyncio.run(exercise())


def test_approach_sink_envelope_leaves_takeoff_default_in_place() -> None:
    controller = load_controller(ROOT)
    assert approved_envelope(controller).signal_bands["vertical_speed.fpm"].minimum == -600.0
    approach = approved_envelope(controller, minimum_vertical_speed_fpm=-900.0)
    assert approach.signal_bands["vertical_speed.fpm"].minimum == -900.0


@pytest.mark.parametrize(
    ("cross", "sink", "ias", "reason"),
    [
        (30.1, -499.0, 65.0, "cross_track"),
        (0.0, -501.0, 65.0, "sink_rate"),
        (0.0, -499.0, 56.9, "airspeed"),
    ],
)
def test_live_2b_uses_precision_approach_thresholds(
    cross: float, sink: float, ias: float, reason: str
) -> None:
    from digital_pilot.ast_approach import approach_scheduler_config

    mission = load_mission(ROOT)
    scenario = SCENARIOS["2B"]
    assert (scenario.wind_speed_kt, scenario.wind_direction_relative_deg) == (14.0, 150.0)
    assert scenario.gust_increment_kt == 6.0 and scenario.maximum_wind_kt == 24.0
    cfg = approach_scheduler_config(mission)
    assert cfg.go_around_gate_agl_ft == 350.0
    scheduler = TacticalModeAndAttentionScheduler(cfg, mission.runway)
    latitude, longitude = mission.runway.from_runway_frame(-1000.0, cross)
    guidance = MissionGuidance(
        phase=MissionPhaseState.APPROACH,
        target_heading_deg=mission.runway.magnetic_heading_deg,
        target_airspeed_kt=65.0,
        target_altitude_ft=None,
        target_pitch_deg=1.0,
        target_roll_deg=0.0,
        target_throttle=0.47,
        source_rule_id="test",
    )
    signals = {
        IAS: ias,
        "airframe.on_ground": False,
        "vertical_speed.fpm": sink,
        "attitude.roll_deg": 0.0,
        "aero.sideslip_deg": 0.0,
        "position.latitude_deg": latitude,
        "position.longitude_deg": longitude,
    }
    for _ in range(11):
        above = sample(**{**signals, "altitude.agl_ft": 350.1})
        assert not scheduler.step(guidance, above, 0.1).go_around_triggered
    below = sample(**{**signals, "altitude.agl_ft": 350.0})
    for _ in range(9):
        assert not scheduler.step(guidance, below, 0.1).go_around_triggered
    directive = scheduler.step(guidance, below, 0.1)
    assert directive.go_around_triggered and directive.reason == reason


@pytest.mark.parametrize("mismatch", [False, True])
def test_1a_four_axis_audit_and_safe_release(mismatch: bool) -> None:
    async def exercise() -> None:
        consent = authorize()
        authority = FlightControlAuthorityManager()
        with pytest.raises(PermissionError):
            FlightControlAuthorityManager().request_lease(
                consent.model_copy(update={"run_id": "another-run"}),
                "G12",
                ttl_s=20,
                max_writes=30,
            )
        authority.request_lease(consent, "G12", ttl_s=20, max_writes=80)
        bench = Bench(authority, mismatch=mismatch)
        if not mismatch:
            bench.paused = 1.0
        evidence: list[dict[str, object]] = []
        runner = AstExercise(
            bench.mission,
            load_controller(ROOT),
            authority,
            bench,
            IndependentReader(bench),
            bench.snapshot,
            evidence.append,
            consent.run_id,
        )
        if mismatch:
            with pytest.raises(RuntimeError, match="Four-axis readback mismatch"):
                await runner.takeoff(consent)
        else:
            result = await runner.takeoff(consent)
            assert result["liftoff_verified"]
            assert runner.control_writes == runner.verified_writes > 10
            assert {"TAKEOFF_ROLL", "ROTATE", "INITIAL_CLIMB"} <= {
                record["phase"] for record in evidence if record["event"] == "independent_readback"
            }
        released = await runner.release()
        assert released["verified"]
        assert released["authority"] == "RELEASED"
        assert bench.writes[-1] == (0.0, 0.0, 0.0, 0.0)
        assert len(released["observations"]) == 2
        assert bench.pause_commands == (1 if mismatch else 2)
        await runner.set_paused(True)
        assert bench.pause_commands == (1 if mismatch else 2)
        assert bench.planepath == (0.0,) * 20

    asyncio.run(exercise())


def test_ground_calibration_measures_surface_and_engine_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fast_sleep(delay: float) -> None:
        pass

    async def exercise() -> None:
        consent = authorize()
        calibration_scene = consent.scene.model_copy(update={"scenario_id": "AST_calibration"})
        consent = consent.model_copy(
            update={
                "operation": "calibration",
                "run_id": "AST-CAL-20261202-T1",
                "scene": calibration_scene,
            }
        )
        consent = consent.model_copy(update={"exact_text": consent.expected_text})
        authority = FlightControlAuthorityManager()
        authority.request_lease(consent, "G12", ttl_s=20, max_writes=400)
        bench = Bench(authority, mismatch=False)
        bench.paused = 1.0
        evidence: list[dict[str, object]] = []
        runner = AstExercise(
            bench.mission,
            load_controller(ROOT),
            authority,
            bench,
            IndependentReader(bench),
            bench.snapshot,
            evidence.append,
            consent.run_id,
        )
        response = await runner.calibrate()
        release = await runner.release()
        assert response["throttle_rpm_increase"] == pytest.approx(144.0)
        assert response["surface_response"]["pitch"][0] == pytest.approx(-4.8)
        assert response["surface_response"]["roll"][:2] == pytest.approx((4.8, -4.8))
        assert response["surface_response"]["yaw"][0] == pytest.approx(4.8)
        assert runner.control_writes == runner.verified_writes
        assert release["verified"]
        assert bench.brake == 1.0
        assert bench.pause_commands == 2

    monkeypatch.setattr("digital_pilot.ast_live.asyncio.sleep", fast_sleep)
    asyncio.run(exercise())


def test_initial_climb_bank_damps_cross_track_velocity():
    mission = load_mission(ROOT)
    heading = math.radians(mission.runway.true_heading_deg)
    leftward_speed = 2.0
    state = sample(
        **{
            "velocity.local_x_mps": -leftward_speed * math.cos(heading),
            "velocity.local_z_mps": -leftward_speed * math.sin(heading),
        }
    )
    assert initial_climb_bank_reference(mission, state, 0) == pytest.approx(7.436, abs=0.01)
    assert initial_climb_bank_reference(mission, state, 40) == 12.0
    assert initial_climb_bank_reference(mission, state, -40) == -12.0
