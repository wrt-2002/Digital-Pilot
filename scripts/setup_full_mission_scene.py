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
from digital_pilot.full_mission import FullMissionConfig, wrapped_heading_error
from digital_pilot.provenance import FlightSceneBaseline, FlightWriteAuthorization
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway
from digital_pilot.types import AircraftStateSnapshot

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml"
RUNS = ROOT / "test-results/runs"


def _number(snapshot: AircraftStateSnapshot, signal: str) -> float:
    value = snapshot.signals.get(signal)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise RuntimeError(f"Full-mission setup readback is unavailable: {signal}")
    return float(value)


def _scene(config: FullMissionConfig) -> FlightSceneBaseline:
    return FlightSceneBaseline(
        simulator_desktop_only=True,
        aircraft_id=config.aircraft_id,
        airport_icao=config.airport_icao,
        runway_id=config.runway.runway_id,
        checkpoint_id="cykf08.threshold.full_mission_setup",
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


async def setup_scene(
    run_id: str, config: FullMissionConfig, *, after_start: bool = False
) -> dict[str, object]:
    package = AircraftPackage.load(ROOT / "configs/aircraft/xplane11.laminar.c172sp.steam")
    reader = ReadOnlyXpcGateway(timeout_s=1.0)
    adapter = AircraftAdapter(package, reader)
    initial = await adapter.read_snapshot()
    if initial.aircraft_id != config.aircraft_id:
        raise PermissionError("Loaded aircraft is not the approved Laminar C172SP")

    scene = _scene(config)
    authorization = FlightWriteAuthorization(
        run_id=run_id,
        basis="standing_instruction",
        received_at=datetime.now(UTC),
        allowed_stages=("G12", "G13", "G14"),
        aircraft_id=config.aircraft_id,
        scene=scene,
        standing_instruction="User requested direct XPC setup for the full mission",
        operator="local_project_operator",
    )
    authority = FlightControlAuthorityManager()
    gateway = ControlledFlightXpcGateway(authority.manager_id)
    authority.request_lease(authorization, "G12", ttl_s=60.0, max_writes=128)
    position = (
        config.runway.threshold_lat_deg,
        config.runway.threshold_lon_deg,
        (config.runway.elevation_ft + 3.0) * 0.3048,
        0.0,
        0.0,
        config.runway.true_heading_deg,
        1.0,
    )

    try:
        await _write_dataref(authority, gateway, "sim/time/paused", 1.0)
        await _write_dataref(
            authority,
            gateway,
            PLANEPATH_OVERRIDE_DATAREF,
            planepath_override_values(True),
        )
        for dataref, value in (
            ("sim/cockpit2/controls/parking_brake_ratio", 1.0),
            ("sim/cockpit2/controls/flap_ratio", 0.0),
            ("sim/cockpit2/controls/elevator_trim", 0.0),
            ("sim/cockpit2/engine/actuators/throttle_ratio", 0.0),
            ("sim/cockpit2/engine/actuators/mixture_ratio", 0.0),
            ("sim/cockpit/engine/fuel_tank_selector", 4.0),
            ("sim/cockpit2/engine/actuators/fuel_pump_on", 0.0),
            ("sim/cockpit2/engine/actuators/ignition_key", 0.0),
            ("sim/flightmodel/engine/ENGN_running", 0.0),
            ("sim/cockpit2/switches/avionics_power_on", 0.0),
            ("sim/cockpit2/electrical/battery_on", 0.0),
            ("sim/cockpit2/switches/beacon_on", 0.0),
            ("sim/cockpit2/switches/strobe_lights_on", 0.0),
            ("sim/cockpit2/switches/landing_lights_on", 0.0),
            ("sim/cockpit2/switches/taxi_light_on", 0.0),
            ("sim/cockpit2/gauges/actuators/barometer_setting_in_hg_pilot", 29.92),
        ):
            await _write_dataref(authority, gateway, dataref, value)
        permit = authority.issue_position_permit(position)
        await gateway.write_position(permit, position)
        for dataref in (
            "sim/flightmodel/position/local_vx",
            "sim/flightmodel/position/local_vy",
            "sim/flightmodel/position/local_vz",
        ):
            await _write_dataref(authority, gateway, dataref, 0.0)
        await _write_dataref(
            authority,
            gateway,
            PLANEPATH_OVERRIDE_DATAREF,
            planepath_override_values(False),
        )
        await _write_dataref(authority, gateway, "sim/time/paused", 0.0)
        await asyncio.sleep(2.0)
        await _write_dataref(authority, gateway, "sim/cockpit2/controls/parking_brake_ratio", 1.0)
        if after_start:
            for dataref, value in (
                ("sim/cockpit2/electrical/battery_on", 1.0),
                ("sim/cockpit2/switches/beacon_on", 1.0),
                ("sim/cockpit2/engine/actuators/fuel_pump_on", 1.0),
                ("sim/cockpit2/engine/actuators/mixture_ratio", 1.0),
                ("sim/cockpit2/engine/actuators/throttle_ratio", 0.08),
                ("sim/cockpit2/engine/actuators/ignition_key", 3.0),
            ):
                await _write_dataref(authority, gateway, dataref, value)
            await asyncio.sleep(1.0)
            await _write_dataref(
                authority,
                gateway,
                "sim/cockpit2/engine/actuators/fuel_pump_on",
                0.0,
            )
            for _ in range(80):
                await _write_dataref(
                    authority,
                    gateway,
                    "sim/cockpit2/engine/actuators/ignition_key",
                    4.0,
                )
                engine_sample = await adapter.read_snapshot()
                if (
                    bool(engine_sample.signals["engine.running"])
                    and _number(engine_sample, "engine.rpm") >= 500.0
                ):
                    break
                await asyncio.sleep(0.05)
            await _write_dataref(
                authority,
                gateway,
                "sim/cockpit2/engine/actuators/ignition_key",
                3.0,
            )
            await asyncio.sleep(1.0)
        final = await adapter.read_snapshot()
        authority.release()
    except BaseException:
        if authority.state.value in {"ACTIVE", "ABORTING"}:
            authority.revoke("full-mission scene setup failed")
        raise

    along, cross = config.runway.to_runway_frame(
        _number(final, "position.latitude_deg"),
        _number(final, "position.longitude_deg"),
    )
    problems: list[str] = []
    if math.hypot(along, cross) > 250.0:
        problems.append("aircraft did not settle at the runway 08 threshold")
    if (
        abs(
            wrapped_heading_error(
                config.targets.runway_heading_deg,
                _number(final, "navigation.heading_deg"),
            )
        )
        > 5.0
    ):
        problems.append("aircraft heading is outside the runway alignment tolerance")
    if not bool(final.signals["airframe.on_ground"]):
        problems.append("aircraft is not on the runway surface")
    if _number(final, "ground.speed_mps") > 0.2:
        problems.append("aircraft is not stationary")
    if _number(final, "controls.parking_brake_ratio") < 0.95:
        problems.append("parking brake is not set")
    engine_running = bool(final.signals["engine.running"])
    engine_rpm = _number(final, "engine.rpm")
    oil_pressure = _number(final, "engine.oil_pressure_psi")
    if after_start:
        if not engine_running or not 500.0 <= engine_rpm <= 1200.0:
            problems.append("engine did not reach the approved after-start RPM range")
        if oil_pressure < 20.0:
            problems.append("engine did not establish minimum oil pressure")
    elif engine_running:
        problems.append("engine did not reach the cold-dark state")
    report: dict[str, object] = {
        "run_id": run_id,
        "operation": (
            "full_mission_threshold_after_start_setup"
            if after_start
            else "full_mission_threshold_scene_setup"
        ),
        "status": "PASS" if not problems else "FAIL",
        "problems": problems,
        "authority_released": True,
        "readback": {
            "runway_along_m": along,
            "runway_cross_m": cross,
            "heading_deg": final.signals["navigation.heading_deg"],
            "ground_speed_mps": final.signals["ground.speed_mps"],
            "on_ground": final.signals["airframe.on_ground"],
            "parking_brake": final.signals["controls.parking_brake_ratio"],
            "engine_running": engine_running,
            "engine_rpm": engine_rpm,
            "engine_oil_pressure_psi": oil_pressure,
            "temperature_c": final.signals["weather.temperature_c"],
        },
    }
    output = RUNS / run_id / "reports/full_mission_scene_setup.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Capability-gated CYKF runway 08 full-mission scene setup"
    )
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--after-start", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(
        setup_scene(
            args.run_id,
            FullMissionConfig.load(args.config),
            after_start=args.after_start,
        )
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
