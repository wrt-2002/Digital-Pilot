"""AST high-energy approach and low-altitude gust exercise on the verified CYKF runway."""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from typing import Any, Literal

from digital_pilot.ast_live import (
    MAXIMUM_GAP_S,
    SAMPLE_PERIOD_S,
    AstAuthorization,
    AstExercise,
    approved_envelope,
    read_finite,
    release_snapshot,
    runway_position,
    verify_common,
)
from digital_pilot.control.four_axis_spm import FourAxisPilotController, FourAxisScheduleOverride
from digital_pilot.control.lateral_guidance import clip
from digital_pilot.control.lateral_state import number, wrapped_degrees
from digital_pilot.control.tactical_scheduler import (
    TacticalControlMode,
    TacticalModeAndAttentionScheduler,
    TacticalScheduleDirective,
    TacticalSchedulerConfig,
)
from digital_pilot.flight_control import (
    PLANEPATH_OVERRIDE_DATAREF,
    FlightControlIntent,
    planepath_override_values,
)
from digital_pilot.full_mission import FullMissionConfig, MissionGuidance, MissionPhaseState
from digital_pilot.types import AircraftStateSnapshot, ControlOutput

ApproachId = Literal["2A", "2B", "2B_LANDING"]
FLAPS = "sim/cockpit2/controls/flap_ratio"
WIND_SPEED = "sim/weather/wind_speed_kt[0]"
WIND_DIRECTION = "sim/weather/wind_direction_degt[0]"
WIND_GUST = "sim/weather/shear_speed_kt[0]"
PREPARE_DATAREFS = {
    "sim/flightmodel/position/local_vx",
    "sim/flightmodel/position/local_vy",
    "sim/flightmodel/position/local_vz",
    FLAPS,
    PLANEPATH_OVERRIDE_DATAREF,
}


@dataclass(frozen=True)
class ApproachScenario:
    scenario_id: ApproachId
    initial_along_m: float
    initial_cross_m: float
    initial_glide_offset_ft: float
    initial_ias_kt: float
    initial_throttle: float
    wind_speed_kt: float
    wind_direction_relative_deg: float
    gust_increment_kt: float

    @property
    def maximum_wind_kt(self) -> float:
        return 24.0 if self.scenario_id == "2B" else 18.0


SCENARIOS: dict[ApproachId, ApproachScenario] = {
    "2A": ApproachScenario("2A", -4500.0, -120.0, 120.0, 77.0, 0.40, 3.0, 0.0, 0.0),
    "2B": ApproachScenario("2B", -5000.0, 0.0, 0.0, 65.0, 0.47, 14.0, 150.0, 6.0),
    "2B_LANDING": ApproachScenario("2B_LANDING", -5000.0, 0.0, 0.0, 65.0, 0.47, 11.0, -90.0, 2.0),
}


def approach_scheduler_config(mission: FullMissionConfig) -> TacticalSchedulerConfig:
    return TacticalSchedulerConfig(
        go_around_gate_agl_ft=350.0,
        instability_confirm_s=mission.targets.approach_instability_hold_s,
        max_approach_cross_track_m=30.0,
        max_approach_sink_fpm=500.0,
        max_approach_speed_error_kt=8.0,
    )


def approach_path_agl_ft(along_m: float) -> float:
    """Three-degree approach directed towards a point 300 m past the threshold."""
    return max(0.0, 300.0 - along_m) * math.tan(math.radians(3.0)) / 0.3048


def expected_wind_true(mission: FullMissionConfig, scenario: ApproachScenario) -> float:
    return (mission.runway.true_heading_deg + scenario.wind_direction_relative_deg) % 360.0


def verify_approach_start(
    mission: FullMissionConfig,
    scenario: ApproachScenario,
    snapshot: AircraftStateSnapshot,
) -> None:
    verify_common(snapshot, allow_paused=True, maximum_wind_kt=scenario.maximum_wind_kt)
    along, cross = runway_position(mission, snapshot)
    relative_glide = (
        number(snapshot, "altitude.msl_ft")
        - mission.runway.elevation_ft
        - approach_path_agl_ft(along)
    )
    if (
        snapshot.signals.get("airframe.on_ground") is not False
        or (abs(along - scenario.initial_along_m) > 240.0)
        or (abs(cross - scenario.initial_cross_m) > 35.0)
        or (abs(relative_glide - scenario.initial_glide_offset_ft) > 58.0)
        or (abs(number(snapshot, "airspeed.indicated_kt") - scenario.initial_ias_kt) > 9.0)
        or not 0.20 <= number(snapshot, "wing.flap_ratio") <= 0.37
        or number(snapshot, "controls.parking_brake_ratio") > 0.02
    ):
        raise PermissionError(
            "The independently read C172 state does not match the approach checkpoint"
        )


def approach_commands(
    mission: FullMissionConfig,
    snapshot: AircraftStateSnapshot,
    along: float,
    cross: float,
) -> tuple[float, float, float]:
    glide_height = approach_path_agl_ft(along)
    altitude_error = (
        mission.runway.elevation_ft + glide_height - number(snapshot, "altitude.msl_ft")
    )
    nominal_sink = -number(snapshot, "ground.speed_mps") * 196.8504 * math.tan(math.radians(3))
    target_sink = nominal_sink + clip(altitude_error * 1.20, 240.0)
    vertical_error = target_sink - number(snapshot, "vertical_speed.fpm")
    pitch = clip(1.0 + 0.008 * vertical_error, 7.0)
    runway_rad = math.radians(mission.runway.true_heading_deg)
    left_velocity = -number(snapshot, "velocity.local_x_mps") * math.cos(runway_rad) - number(
        snapshot, "velocity.local_z_mps"
    ) * math.sin(runway_rad)
    target_left_velocity = clip(-0.10 * cross, 5.0)
    acceleration = 0.72 * (left_velocity - target_left_velocity)
    bank = clip(math.degrees(math.atan2(acceleration, 9.80665)), 10.0)
    return pitch, bank, altitude_error


async def _write_setup(exercise: AstExercise, ref: str, values: tuple[float, ...]) -> None:
    if ref not in PREPARE_DATAREFS:
        raise PermissionError("Unexpected approach setup DataRef")
    permit = exercise.authority.issue_dataref_permit(ref, values)
    await exercise.gateway.write_dataref(permit, ref, values)
    exercise.audit({"event": "scene_setup_dataref", "ref": ref, "values": values})


async def verify_weather(exercise: AstExercise, scenario: ApproachScenario) -> None:
    refs = ("sim/weather/use_real_weather_bool", WIND_SPEED, WIND_DIRECTION, WIND_GUST)
    mode, speed, direction, gust = await read_finite(exercise.reader, refs)
    true_heading = expected_wind_true(exercise.mission, scenario)
    if (
        mode != (0.0,)
        or abs(speed[0] - scenario.wind_speed_kt) > 0.1
        or abs(gust[0] - scenario.gust_increment_kt) > 0.1
        or abs(wrapped_degrees(true_heading, direction[0])) > 4.0
    ):
        raise RuntimeError(
            f"Approach native weather profile did not read back: {speed}, {direction}, {gust}"
        )
    exercise.audit(
        {
            "event": "approach_weather",
            "speed_kt": speed[0],
            "heading_true_deg": direction[0],
            "gust_kt": gust[0],
        }
    )


async def prepare_approach(
    exercise: AstExercise,
    scenario: ApproachScenario,
    *,
    check_weather: bool = True,
) -> dict[str, Any]:
    original = await release_snapshot(exercise.reader)
    if (
        not original["paused"]
        or original["autopilot"]
        or original["override_planepath"] != list(planepath_override_values(False))
        or any(abs(v) > 0.02 for v in original["controls"].values())
    ):
        raise PermissionError("Approach setup requires a paused and neutralized isolated simulator")
    if check_weather:
        await verify_weather(exercise, scenario)
    mission = exercise.mission
    lat, lon = mission.runway.from_runway_frame(scenario.initial_along_m, scenario.initial_cross_m)
    msl_ft = (
        mission.runway.elevation_ft
        + approach_path_agl_ft(scenario.initial_along_m)
        + scenario.initial_glide_offset_ft
    )
    runway_true = mission.runway.true_heading_deg
    radians = math.radians(runway_true)
    cas = (
        (scenario.initial_ias_kt + 21.0) / 1.3
        if scenario.initial_ias_kt < 70
        else scenario.initial_ias_kt
    )
    tas_mps = cas * 1.035 * 0.514444
    wind_angle = math.radians(expected_wind_true(mission, scenario))
    wind_mps = scenario.wind_speed_kt * 0.514444
    east = tas_mps * math.sin(radians) - wind_mps * math.sin(wind_angle)
    north = tas_mps * math.cos(radians) - wind_mps * math.cos(wind_angle)

    await exercise.set_brake(False)
    await _write_setup(exercise, FLAPS, (0.33333333,))
    await _write_setup(exercise, PLANEPATH_OVERRIDE_DATAREF, planepath_override_values(True))
    try:
        override = (await read_finite(exercise.reader, (PLANEPATH_OVERRIDE_DATAREF,)))[0]
        if override != planepath_override_values(True):
            raise RuntimeError("Independent readback did not confirm the approach setup override")
        position = (lat, lon, msl_ft * 0.3048, 1.0, 0.0, runway_true, 1.0)
        permit = exercise.authority.issue_position_permit(position)
        await exercise.gateway.write_position(permit, position)
        exercise.audit({"event": "scene_setup_posi", "values": position})
        await _write_setup(exercise, "sim/flightmodel/position/local_vx", (east,))
        await _write_setup(exercise, "sim/flightmodel/position/local_vy", (-1.7,))
        await _write_setup(exercise, "sim/flightmodel/position/local_vz", (-north,))
    finally:
        await _write_setup(exercise, PLANEPATH_OVERRIDE_DATAREF, planepath_override_values(False))
    override = (await read_finite(exercise.reader, (PLANEPATH_OVERRIDE_DATAREF,)))[0]
    if override != planepath_override_values(False):
        raise RuntimeError("Independent readback did not confirm normal approach physics")
    initial = await exercise.snapshot()
    await exercise.send(
        ControlOutput(
            control_model_id="AST_approach_setup",
            pitch=0,
            roll=0,
            yaw=0,
            throttle=scenario.initial_throttle,
        ),
        initial,
        "APPROACH_SETUP",
    )
    await exercise.set_paused(False)
    await asyncio.sleep(2.5)
    settled = await exercise.snapshot()
    verify_approach_start(mission, scenario, settled)
    along, cross = runway_position(mission, settled)
    return {
        "along_m": along,
        "cross_track_m": cross,
        "ias_kt": number(settled, "airspeed.indicated_kt"),
        "agl_ft": number(settled, "altitude.agl_ft"),
        "physics_settled": True,
    }


async def run_approach(
    exercise: AstExercise,
    authorization: AstAuthorization,
    scenario: ApproachScenario,
    *,
    check_weather: bool = True,
) -> dict[str, Any]:
    mission = exercise.mission
    controller = exercise.benchmark or FourAxisPilotController(exercise.config)
    legacy_scheduler = TacticalModeAndAttentionScheduler(
        approach_scheduler_config(mission), mission.runway
    )

    nominal_crosswind_kt = scenario.wind_speed_kt * math.sin(
        math.radians(scenario.wind_direction_relative_deg)
    )
    envelope = approved_envelope(exercise.config, minimum_vertical_speed_fpm=-900.0)
    before = await exercise.snapshot()
    verify_approach_start(mission, scenario, before)
    if check_weather:
        await verify_weather(exercise, scenario)
    await exercise.send(
        ControlOutput(
            control_model_id="AST_approach_initial_power",
            pitch=0,
            roll=0,
            yaw=0,
            throttle=scenario.initial_throttle,
        ),
        before,
        "APPROACH_ARMING",
    )
    await exercise.set_paused(False)
    previous_time = None
    climb_trigger_agl = None
    stable_duration = 0.0
    max_cross = 0.0
    max_beta = 0.0
    previous_airborne_sink = None
    flare_started = False
    previous_throttle = scenario.initial_throttle
    pulses = 0
    start = time.monotonic()
    for index in range(1800):
        await asyncio.sleep(max(0.0, start + SAMPLE_PERIOD_S * index - time.monotonic()))
        snapshot = await exercise.snapshot()
        verify_common(snapshot, maximum_wind_kt=scenario.maximum_wind_kt)
        exercise.verify_pilot(snapshot)
        clock = number(snapshot, "simulator.time_s")
        dt = SAMPLE_PERIOD_S if previous_time is None else clock - previous_time
        if not 0.0 < dt <= MAXIMUM_GAP_S:
            raise RuntimeError("Approach simulator clock became discontinuous")
        previous_time = clock
        along, cross = runway_position(mission, snapshot)
        ias = number(snapshot, "airspeed.indicated_kt")
        agl = number(snapshot, "altitude.agl_ft")
        climb = number(snapshot, "vertical_speed.fpm")
        beta = abs(number(snapshot, "aero.sideslip_deg"))
        wind_kt = number(snapshot, "ast.wind_speed_kt")
        relative_wind = math.radians(
            wrapped_degrees(
                number(snapshot, "ast.wind_heading_deg_mag"),
                mission.runway.magnetic_heading_deg,
            )
        )
        headwind_kt = wind_kt * math.cos(relative_wind)
        crosswind_from_right_kt = wind_kt * math.sin(relative_wind)
        max_cross = max(max_cross, abs(cross))
        max_beta = max(max_beta, beta)
        if snapshot.signals["airframe.on_ground"] is True:
            if not flare_started or not 0 <= along <= 650 or abs(cross) > 12.0:
                raise RuntimeError("Unexpected or out-of-corridor ground contact on approach")
            if previous_airborne_sink is None:
                raise RuntimeError("Touchdown has no immediately preceding airborne observation")
            sink = max(0.0, -climb, previous_airborne_sink)
            if sink >= 400:
                raise RuntimeError(f"Touchdown sink exceeded the criterion: {sink:.1f} ft/min")
            return {
                "touchdown_along_m": along,
                "touchdown_cross_track_m": cross,
                "touchdown_sink_fpm": sink,
                "throttle_discrete_steps": pulses,
            }
        previous_airborne_sink = -climb
        if beta > 10.0 or not 45 <= ias <= 90 or abs(cross) > 160:
            raise RuntimeError(
                f"Approach envelope exceeded: beta={beta:.2f}, IAS={ias:.2f}, cross={cross:.2f}"
            )
        pitch, bank, altitude_error = approach_commands(mission, snapshot, along, cross)
        guidance = MissionGuidance(
            phase=MissionPhaseState.APPROACH,
            target_heading_deg=mission.runway.magnetic_heading_deg,
            target_airspeed_kt=65.0,
            target_altitude_ft=mission.runway.elevation_ft + approach_path_agl_ft(along),
            target_pitch_deg=pitch,
            target_roll_deg=bank,
            target_throttle=scenario.initial_throttle,
            source_rule_id=f"ast_{scenario.scenario_id}_approach",
        )
        schedule: FourAxisScheduleOverride | TacticalScheduleDirective
        if isinstance(controller, FourAxisPilotController):
            schedule = legacy_scheduler.step(
                guidance,
                snapshot,
                dt,
                channel_uncertainties=controller.channel_uncertainties,
                crosswind_from_right_kt=nominal_crosswind_kt,
            )
        else:
            schedule = controller.schedule(guidance, snapshot, dt, nominal_crosswind_kt)
        directive = schedule if isinstance(schedule, TacticalScheduleDirective) else None
        phase = MissionPhaseState.APPROACH
        if directive is not None and directive.go_around_triggered:
            climb_trigger_agl = agl
            exercise.audit(
                {
                    "event": "go_around_triggered",
                    "trigger_agl_ft": agl,
                    "reason": directive.reason,
                    "ias_kt": ias,
                    "sink_fpm": -climb,
                    "headwind_kt": headwind_kt,
                    "cross_track_m": cross,
                    "recommended_flap_ratio": directive.recommended_flap_ratio,
                }
            )
            if scenario.scenario_id != "2B":
                raise RuntimeError(f"Approach required a go-around: {directive.reason}")
        if climb_trigger_agl is not None:
            phase = MissionPhaseState.GO_AROUND
            if agl > climb_trigger_agl + 150 and climb > 250 and ias >= 60:
                return {
                    "go_around_trigger_agl_ft": climb_trigger_agl,
                    "climb_endpoint_agl_ft": agl,
                    "climb_fpm": climb,
                    "max_abs_cross_track_m": max_cross,
                    "max_abs_sideslip_deg": max_beta,
                    "throttle_discrete_steps": pulses,
                }
        elif scenario.scenario_id == "2B" and agl < 100:
            raise RuntimeError("The gust-boundary approach never triggered a measured go-around")
        elif (
            directive is not None and directive.mode is TacticalControlMode.FLARE_DECRAB_PREVIEW
        ) or (directive is None and scenario.scenario_id == "2B_LANDING" and agl <= 28.0):
            if scenario.scenario_id != "2B_LANDING" or not -200 <= along <= 650:
                raise RuntimeError("Flare requested outside the landing corridor")
            phase = MissionPhaseState.FLARE
            flare_started = True
        if scenario.scenario_id == "2A":
            stable = abs(cross) <= 12 and abs(ias - 65.0) <= 6 and abs(altitude_error) <= 55
            stable_duration = stable_duration + dt if stable else 0.0
            if agl <= 250 and stable_duration >= 3.0:
                return {
                    "stable_reacquisition_agl_ft": agl,
                    "stable_duration_s": stable_duration,
                    "ias_kt": ias,
                    "cross_track_m": cross,
                    "altitude_error_ft": altitude_error,
                    "max_abs_cross_track_m": max_cross,
                    "max_abs_sideslip_deg": max_beta,
                    "throttle_discrete_steps": pulses,
                }
            if agl < 150:
                raise RuntimeError("High-energy approach did not re-intercept above 150 ft AGL")
        if directive is None and phase is MissionPhaseState.FLARE:
            guidance = guidance.model_copy(
                update={
                    "phase": phase,
                    "target_throttle": 0.0,
                    "target_pitch_deg": clip(4.2 + 0.014 * (-100 - climb), 9.5),
                }
            )
        output = controller.step(guidance, snapshot, dt, schedule=schedule)
        if exercise.benchmark is not None and exercise.benchmark.model in (
            "M0_PID",
            "M1_Vanilla_Hess",
        ):
            delta = (output.throttle or 0.0) - previous_throttle
        else:
            delta = output.metadata["dm_4axis_spm"]["energy"]["throttle_step_delta"]
        previous_throttle = output.throttle or 0.0
        pulses += abs(delta) > 1e-12
        decision = envelope.review(
            FlightControlIntent(
                run_id=exercise.run_id,
                stage="G12",
                phase_id=phase.value,
                requested_output=output,
                upstream_intent_id=f"ast:{snapshot.sequence}",
                telemetry_id=str(snapshot.sequence),
                simulator_time_s=clock,
            ),
            snapshot,
            authorization,
            authorization.scene,
            fingerprint_matches=True,
            telemetry_healthy=True,
            conflict_detected=False,
        )
        if not decision.allowed:
            raise RuntimeError("; ".join(decision.reasons))
        await exercise.send(
            output,
            snapshot,
            phase.value,
            {
                "ias_kt": ias,
                "agl_ft": agl,
                "climb_fpm": climb,
                "along_m": along,
                "cross_track_m": cross,
                "glide_error_ft": altitude_error,
                "headwind_kt": headwind_kt,
                "crosswind_from_right_kt": crosswind_from_right_kt,
            },
        )
    raise RuntimeError("Approach scenario timed out")
