from __future__ import annotations

import argparse
import asyncio
import json
import math
from datetime import UTC, datetime
from pathlib import Path

from digital_pilot.flight_control import (
    PLANEPATH_OVERRIDE_DATAREF,
    ControlledFlightXpcGateway,
    FlightControlAuthorityManager,
    planepath_override_values,
)
from digital_pilot.full_mission import (
    FullMissionConfig,
    effective_airspeed_kt,
    wrapped_heading_error,
)
from digital_pilot.provenance import (
    FlightSceneBaseline,
    FlightWriteAuthorization,
)
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway
from digital_pilot.types import AircraftStateSnapshot

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml"
RUNS = ROOT / "test-results/runs"


def _number(snapshot: AircraftStateSnapshot, signal: str) -> float:
    value = snapshot.signals.get(signal)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise RuntimeError(f"Scene-setup numeric readback is unavailable: {signal}")
    return float(value)


def _scene(config: FullMissionConfig) -> FlightSceneBaseline:
    return FlightSceneBaseline(
        simulator_desktop_only=True,
        aircraft_id=config.aircraft_id,
        airport_icao=config.airport_icao,
        runway_id=config.runway.runway_id,
        checkpoint_id="cykf08.rwy08.return_final.scene_setup",
        scenario_id=config.config_id,
        scenario_version=config.version,
        weather_profile_id="xu2024.cykf.clear_calm_24c",
        payload_profile_id="c172sp.standard",
        center_of_gravity_profile_id="c172sp.standard",
        failure_profile_id="none",
        multiplayer_disabled=True,
        external_systems_disconnected=True,
        no_control_conflict=True,
        emergency_stop_ready=True,
        operator_monitoring=True,
        emergency_stop_method="Ctrl+C then local flight emergency-stop handler",
    )


async def _write_dataref(
    authority: FlightControlAuthorityManager,
    gateway: ControlledFlightXpcGateway,
    dataref: str,
    value: float | tuple[float, ...],
) -> None:
    values = value if isinstance(value, tuple) else (value,)
    permit = authority.issue_dataref_permit(dataref, values)
    await gateway.write_dataref(permit, dataref, values)


async def setup_scene(run_id: str, config: FullMissionConfig) -> dict[str, object]:
    package = AircraftPackage.load(ROOT / "configs/aircraft/xplane11.laminar.c172sp.steam")
    # Auto-start and aircraft-state transitions can occupy an X-Plane frame
    # longer than the normal 250 ms sampling deadline.  Scene setup remains
    # fail-closed but allows one second for each independent readback.
    read_gateway = ReadOnlyXpcGateway(timeout_s=1.0)
    read_adapter = AircraftAdapter(package, read_gateway)
    initial = await read_adapter.read_snapshot()
    if initial.aircraft_id != config.aircraft_id:
        raise PermissionError("Loaded aircraft is not the approved Laminar C172SP")
    initial_rpm = _number(initial, "engine.rpm")
    preserve_running_engine = bool(initial.signals["engine.running"]) and initial_rpm >= 300.0

    scene = _scene(config)
    authorization = FlightWriteAuthorization(
        run_id=run_id,
        basis="standing_instruction",
        received_at=datetime.now(UTC),
        allowed_stages=("G12", "G13", "G14"),
        aircraft_id=config.aircraft_id,
        scene=scene,
        standing_instruction=(
            "User explicitly requested direct XPC setup for the landing-debug scene"
        ),
        operator="local_project_operator",
    )
    authority = FlightControlAuthorityManager()
    gateway = ControlledFlightXpcGateway(authority.manager_id)
    authority.request_lease(authorization, "G13", ttl_s=60.0, max_writes=256)

    waypoint = next(
        item
        for item in config.route.waypoints
        if item.waypoint_id == config.landing_debug_checkpoint.waypoint_id
    )
    # XPlaneConnect 1.2.1 uses seven float32 values for POSI, but altitude
    # retains the protocol unit of metres above MSL.
    legacy_altitude_m = waypoint.altitude_ft * 0.3048
    true_heading_deg = config.runway.true_heading_deg
    speed_mps = waypoint.target_airspeed_kt / 1.9438444924
    heading_rad = math.radians(true_heading_deg)
    local_vx = speed_mps * math.sin(heading_rad)
    local_vz = -speed_mps * math.cos(heading_rad)
    local_vy = -300.0 * 0.00508
    position = (
        waypoint.latitude_deg,
        waypoint.longitude_deg,
        legacy_altitude_m,
        0.0,
        0.0,
        true_heading_deg,
        1.0,
    )
    ground_position = (
        config.runway.threshold_lat_deg,
        config.runway.threshold_lon_deg,
        (config.runway.elevation_ft + 3.0) * 0.3048,
        0.0,
        0.0,
        true_heading_deg,
        1.0,
    )

    try:
        await _write_dataref(authority, gateway, "sim/time/paused", 1.0)
        for dataref, value in (
            ("sim/cockpit2/electrical/battery_on", 1.0),
            ("sim/cockpit/engine/fuel_tank_selector", 4.0),
            ("sim/cockpit2/engine/actuators/throttle_ratio", 0.08),
            ("sim/cockpit2/controls/flap_ratio", 0.0),
            ("sim/cockpit2/controls/parking_brake_ratio", 1.0),
            ("sim/cockpit2/gauges/actuators/barometer_setting_in_hg_pilot", 29.92),
            # This X-Plane 11 weather model reports about 8.6 C below its
            # sea-level setting at the injected 1,800 ft checkpoint. The value
            # below was identified from live readback and produces 24 C ambient.
            ("sim/weather/temperature_sealevel_c", 32.6),
        ):
            await _write_dataref(authority, gateway, dataref, value)
        engine_started = preserve_running_engine
        maximum_start_rpm = initial_rpm if preserve_running_engine else 0.0
        if not preserve_running_engine:
            await _write_dataref(
                authority,
                gateway,
                "sim/cockpit2/engine/actuators/mixture_ratio",
                0.0,
            )
            ground_position_permit = authority.issue_position_permit(ground_position)
            await gateway.write_position(ground_position_permit, ground_position)
            await _write_dataref(
                authority,
                gateway,
                PLANEPATH_OVERRIDE_DATAREF,
                planepath_override_values(False),
            )
            await _write_dataref(authority, gateway, "sim/time/paused", 0.0)
            await asyncio.sleep(1.0)
            await _write_dataref(authority, gateway, "sim/cockpit2/switches/beacon_on", 1.0)
            await _write_dataref(
                authority, gateway, "sim/cockpit2/engine/actuators/fuel_pump_on", 1.0
            )
            await _write_dataref(
                authority,
                gateway,
                "sim/cockpit2/engine/actuators/mixture_ratio",
                1.0,
            )
            await asyncio.sleep(5.0)
            await _write_dataref(
                authority,
                gateway,
                "sim/cockpit2/engine/actuators/mixture_ratio",
                0.0,
            )
            await _write_dataref(
                authority, gateway, "sim/cockpit2/engine/actuators/fuel_pump_on", 0.0
            )
            await _write_dataref(
                authority, gateway, "sim/cockpit2/engine/actuators/ignition_key", 3.0
            )
            for index in range(60):
                await _write_dataref(
                    authority,
                    gateway,
                    "sim/cockpit2/engine/actuators/ignition_key",
                    4.0,
                )
                if index == 6:
                    await _write_dataref(
                        authority,
                        gateway,
                        "sim/cockpit2/engine/actuators/mixture_ratio",
                        1.0,
                    )
                current = await read_adapter.read_snapshot()
                current_rpm = _number(current, "engine.rpm")
                maximum_start_rpm = max(maximum_start_rpm, current_rpm)
                engine_started = bool(current.signals["engine.running"]) and current_rpm >= 300.0
                if engine_started:
                    break
                await asyncio.sleep(0.05)
        await _write_dataref(authority, gateway, "sim/cockpit2/engine/actuators/ignition_key", 3.0)
        await _write_dataref(authority, gateway, "sim/cockpit2/engine/actuators/mixture_ratio", 1.0)
        await _write_dataref(
            authority, gateway, "sim/cockpit2/engine/actuators/throttle_ratio", 0.35
        )
        await _write_dataref(authority, gateway, "sim/time/paused", 1.0)
        await _write_dataref(
            authority,
            gateway,
            PLANEPATH_OVERRIDE_DATAREF,
            planepath_override_values(True),
        )
        await _write_dataref(authority, gateway, "sim/cockpit2/controls/parking_brake_ratio", 0.0)
        final_position_permit = authority.issue_position_permit(position)
        await gateway.write_position(final_position_permit, position)
        await _write_dataref(authority, gateway, "sim/time/paused", 0.0)
        for dataref, value in (
            ("sim/flightmodel/position/local_vx", local_vx),
            ("sim/flightmodel/position/local_vy", local_vy),
            ("sim/flightmodel/position/local_vz", local_vz),
            # With planepath frozen X-Plane retains stale derived airspeed
            # indications even though the local velocity vector is current.
            # Synchronize the atomic checkpoint readback; normal physics owns
            # both values again as soon as the mission executor takes over.
            ("sim/flightmodel/position/true_airspeed", speed_mps),
            (
                "sim/flightmodel/position/indicated_airspeed2",
                waypoint.target_airspeed_kt,
            ),
        ):
            await _write_dataref(authority, gateway, dataref, value)
        # Give X-Plane a short physics frame window to refresh derived IAS,
        # barometric altitude and VSI from the injected geometric state, then
        # re-freeze for the atomic handoff to the landing executor.
        await _write_dataref(
            authority,
            gateway,
            PLANEPATH_OVERRIDE_DATAREF,
            planepath_override_values(False),
        )
        # One full second is required after a ground shutdown on this aircraft
        # for X-Plane to clear stale tire compression/on-ground state and
        # regenerate the derived airspeed indications from the injected local
        # velocity.  The state is frozen again before process handoff.
        await asyncio.sleep(1.0)
        await _write_dataref(
            authority,
            gateway,
            PLANEPATH_OVERRIDE_DATAREF,
            planepath_override_values(True),
        )
        # Teleporting from a prior failed descent leaves the mechanical
        # altimeter/VSI filters carrying stale history even though geometric
        # elevation and velocity are already correct.  Synchronize both pilot
        # indications to the reviewed checkpoint before handing off.
        for dataref, value in (
            ("sim/flightmodel/misc/h_ind", waypoint.altitude_ft),
            ("sim/flightmodel/misc/h_ind2", waypoint.altitude_ft),
            ("sim/flightmodel/position/vh_ind_fpm", -300.0),
            ("sim/flightmodel/position/vh_ind_fpm2", -300.0),
        ):
            await _write_dataref(authority, gateway, dataref, value)
        # Keep planepath frozen across the short process handoff.  The landing
        # executor consumes a fresh capability and releases this override only
        # after it owns the control loop, preventing an uncontrolled fall in
        # the setup-to-execution gap.
        await asyncio.sleep(0.1)
        final = await read_adapter.read_snapshot()
        override_values = await read_gateway.read_datarefs((PLANEPATH_OVERRIDE_DATAREF,))
        planepath_override = override_values[0][0]
        authority.release()
    except BaseException:
        if authority.state.value in {"ACTIVE", "ABORTING"}:
            authority.revoke("landing-debug scene setup failed")
        raise

    target_along, target_cross = config.runway.to_runway_frame(
        waypoint.latitude_deg, waypoint.longitude_deg
    )
    actual_along, actual_cross = config.runway.to_runway_frame(
        _number(final, "position.latitude_deg"),
        _number(final, "position.longitude_deg"),
    )
    distance_m = math.hypot(actual_along - target_along, actual_cross - target_cross)
    readback_heading = _number(final, "navigation.heading_deg")
    readback_speed = effective_airspeed_kt(final)
    readback_altitude = _number(final, "altitude.msl_ft")
    readback_vertical_speed = _number(final, "vertical_speed.fpm")
    readback_flaps = _number(final, "wing.flap_ratio")
    problems: list[str] = []
    checkpoint = config.landing_debug_checkpoint
    if distance_m > checkpoint.position_tolerance_m:
        problems.append(f"position readback is {distance_m:.1f} m from return.final")
    if abs(readback_altitude - waypoint.altitude_ft) > checkpoint.altitude_tolerance_ft:
        problems.append("altitude readback is outside landing-debug tolerance")
    if abs(readback_speed - waypoint.target_airspeed_kt) > checkpoint.airspeed_tolerance_kt:
        problems.append("airspeed readback is outside landing-debug tolerance")
    if (
        abs(wrapped_heading_error(config.targets.runway_heading_deg, readback_heading))
        > checkpoint.heading_tolerance_deg
    ):
        problems.append("heading readback is outside landing-debug tolerance")
    if not (
        checkpoint.vertical_speed_min_fpm
        <= readback_vertical_speed
        <= checkpoint.vertical_speed_max_fpm
    ):
        problems.append("vertical-speed readback is outside landing-debug tolerance")
    if readback_flaps > checkpoint.maximum_flap_ratio:
        problems.append("flap readback is outside landing-debug tolerance")
    if not bool(final.signals["engine.running"]):
        problems.append("engine did not reach running state")
    if bool(final.signals["simulator.paused"]):
        problems.append("simulator remained paused after setup")
    if planepath_override < 0.5:
        problems.append("planepath handoff freeze was not retained")
    report: dict[str, object] = {
        "run_id": run_id,
        "operation": "landing_debug_scene_setup",
        "status": "PASS" if not problems else "FAIL",
        "problems": problems,
        "authority_released": True,
        "target": {
            "latitude_deg": waypoint.latitude_deg,
            "longitude_deg": waypoint.longitude_deg,
            "altitude_msl_ft": waypoint.altitude_ft,
            "airspeed_kt": waypoint.target_airspeed_kt,
            "magnetic_heading_deg": config.targets.runway_heading_deg,
            "vertical_speed_fpm": -300.0,
        },
        "readback": {
            "distance_from_checkpoint_m": distance_m,
            "altitude_msl_ft": readback_altitude,
            "altitude_agl_ft": final.signals["altitude.agl_ft"],
            "effective_airspeed_kt": readback_speed,
            "magnetic_heading_deg": readback_heading,
            "vertical_speed_fpm": readback_vertical_speed,
            "engine_running": final.signals["engine.running"],
            "preserved_running_engine": preserve_running_engine,
            "maximum_start_rpm": maximum_start_rpm,
            "flap_ratio": readback_flaps,
            "simulator_paused": final.signals["simulator.paused"],
            "planepath_override": planepath_override,
        },
    }
    output = RUNS / run_id / "reports/landing_debug_scene_setup.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(
        description="Capability-gated XPC setup for the CYKF runway 08 landing-debug checkpoint"
    )
    value.add_argument("--run-id", required=True)
    value.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    value.add_argument("--execute", action="store_true", required=True)
    return value


def main() -> int:
    args = parser().parse_args()
    config = FullMissionConfig.load(args.config)
    report = asyncio.run(setup_scene(args.run_id, config))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
