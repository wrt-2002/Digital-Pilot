from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from digital_pilot.flight_control import (
    PLANEPATH_OVERRIDE_DATAREF,
    ControlledFlightXpcGateway,
    FlightControlAuthorityManager,
    planepath_override_values,
)
from digital_pilot.full_mission import FullMissionConfig
from digital_pilot.provenance import FlightSceneBaseline, FlightWriteAuthorization
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml"


async def release(run_id: str) -> dict[str, object]:
    config = FullMissionConfig.load(CONFIG)
    package = AircraftPackage.load(ROOT / "configs/aircraft/xplane11.laminar.c172sp.steam")
    reader = ReadOnlyXpcGateway(timeout_s=1.0)
    adapter = AircraftAdapter(package, reader)
    initial = await adapter.read_snapshot()
    if not bool(initial.signals["engine.running"]):
        raise PermissionError("Planepath release requires the confirmed running engine")
    scene = FlightSceneBaseline(
        simulator_desktop_only=True,
        aircraft_id=config.aircraft_id,
        airport_icao=config.airport_icao,
        runway_id=config.runway.runway_id,
        checkpoint_id="cykf08.threshold.planepath_release",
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
    authorization = FlightWriteAuthorization(
        run_id=run_id,
        basis="standing_instruction",
        received_at=datetime.now(UTC),
        allowed_stages=("G12", "G13", "G14"),
        aircraft_id=config.aircraft_id,
        scene=scene,
        standing_instruction="User requested the continuous full-mission demonstration",
        operator="local_project_operator",
    )
    authority = FlightControlAuthorityManager()
    gateway = ControlledFlightXpcGateway(authority.manager_id)
    authority.request_lease(authorization, "G12", ttl_s=10.0, max_writes=2)
    zeros = planepath_override_values(False)
    permit = authority.issue_dataref_permit(PLANEPATH_OVERRIDE_DATAREF, zeros)
    await gateway.write_dataref(permit, PLANEPATH_OVERRIDE_DATAREF, zeros)
    await asyncio.sleep(2.0)
    values = await reader.read_datarefs((PLANEPATH_OVERRIDE_DATAREF,))
    final = await adapter.read_snapshot()
    authority.release()
    return {
        "run_id": run_id,
        "override_values": values[0],
        "engine_running": final.signals["engine.running"],
        "engine_rpm": final.signals["engine.rpm"],
        "on_ground": final.signals["airframe.on_ground"],
        "agl_ft": final.signals["altitude.agl_ft"],
        "ground_speed_mps": final.signals["ground.speed_mps"],
        "parking_brake": final.signals["controls.parking_brake_ratio"],
        "authority_released": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Release frozen full-mission planepath")
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    report = asyncio.run(release(args.run_id))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    override_values = report.get("override_values")
    if not isinstance(override_values, list):
        return 1
    return 0 if not any(float(value) for value in override_values) else 1


if __name__ == "__main__":
    raise SystemExit(main())
