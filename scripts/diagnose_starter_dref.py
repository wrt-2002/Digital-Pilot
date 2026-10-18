from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Mapping
from pathlib import Path

from digital_pilot.flight_control import (
    ControlledFlightXpcGateway,
    FlightControlAuthorityManager,
)
from digital_pilot.provenance import FlightWriteAuthorization
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage

ROOT = Path(__file__).resolve().parents[1]
IGNITION = "sim/cockpit2/engine/actuators/ignition_key"


def _number(signals: Mapping[str, object], name: str) -> float:
    value = signals.get(name)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise PermissionError(f"Numeric diagnostic signal unavailable: {name}")
    return float(value)


async def diagnose(session_path: Path, pulses: int, command: str | None) -> None:
    session = json.loads(session_path.read_text(encoding="utf-8"))
    authorization = FlightWriteAuthorization.model_validate(session["authorization"])
    package = AircraftPackage.load(ROOT / "configs/aircraft/xplane11.laminar.c172sp.steam")
    authority = FlightControlAuthorityManager()
    gateway = ControlledFlightXpcGateway(authority.manager_id)
    adapter = AircraftAdapter(package, gateway)
    initial = await adapter.read_snapshot()
    signals = initial.signals
    safe = (
        signals.get("engine.running") is False
        and _number(signals, "engine.mixture_ratio") <= 0.02
        and _number(signals, "controls.parking_brake_ratio") >= 0.95
        and _number(signals, "ground.speed_mps") <= 0.05
    )
    if not safe:
        raise PermissionError("Starter diagnostic safety preconditions are not met")
    maximum_writes = 6 if command is not None else pulses + 1
    authority.request_lease(authorization, "G12", ttl_s=10.0, max_writes=maximum_writes)
    try:
        if command is not None:
            for dataref, value in (
                ("sim/cockpit2/electrical/battery_on", 1.0),
                (IGNITION, 3.0),
            ):
                permit = authority.issue_dataref_permit(dataref, (value,))
                await gateway.write_dataref(permit, dataref, (value,))
            begin_permit = authority.issue_command_permit(command, "begin")
            await gateway.write_command(begin_permit, command, "begin")
        for sample in range(pulses):
            if command is None:
                permit = authority.issue_dataref_permit(IGNITION, (4.0,))
                await gateway.write_dataref(permit, IGNITION, (4.0,))
            snapshot = await adapter.read_snapshot()
            print(
                json.dumps(
                    {
                        "sample": sample,
                        "stale_signals": sorted(snapshot.stale_signals),
                        "stale_values": {
                            name: snapshot.signals[name] for name in sorted(snapshot.stale_signals)
                        },
                        "ignition_key": snapshot.signals["ignition.key_position"],
                        "engine_rpm": snapshot.signals["engine.rpm"],
                    },
                    ensure_ascii=False,
                )
            )
            await asyncio.sleep(0.05)
    finally:
        if command is not None:
            end_permit = authority.issue_command_permit(command, "end")
            await gateway.write_command(end_permit, command, "end")
            for dataref, value in ((IGNITION, 0.0), ("sim/cockpit2/electrical/battery_on", 0.0)):
                permit = authority.issue_dataref_permit(dataref, (value,))
                await gateway.write_dataref(permit, dataref, (value,))
        else:
            permit = authority.issue_dataref_permit(IGNITION, (3.0,))
            await gateway.write_dataref(permit, IGNITION, (3.0,))
        authority.release()


def main() -> None:
    parser = argparse.ArgumentParser(description="Safely diagnose C172 starter DREF")
    parser.add_argument("session", type=Path)
    parser.add_argument("--pulses", type=int, default=1, choices=range(1, 101))
    parser.add_argument(
        "--command",
        choices=("sim/starters/engage_starter_1", "sim/engines/engage_starters"),
    )
    args = parser.parse_args()
    asyncio.run(diagnose(args.session, args.pulses, args.command))


if __name__ == "__main__":
    main()
