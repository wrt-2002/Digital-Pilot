from __future__ import annotations

from pathlib import Path

import pytest

from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage


class FakeGateway:
    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        array_lengths = {
            "sim/flightmodel2/gear/tire_vertical_deflection_mtr": 3,
        }
        return tuple((0.0,) * array_lengths.get(dataref, 1) for dataref in datarefs)


class StarterReboundGateway(FakeGateway):
    def __init__(self, rpm: float) -> None:
        self.rpm = rpm

    async def read_datarefs(self, datarefs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        rows = list(await super().read_datarefs(datarefs))
        rpm_dataref = "sim/cockpit2/engine/indicators/engine_speed_rpm"
        rows[datarefs.index(rpm_dataref)] = (self.rpm,)
        return tuple(rows)


@pytest.mark.asyncio
async def test_adapter_is_only_layer_that_maps_datarefs() -> None:
    package = AircraftPackage.load(Path("configs/aircraft/xplane11.laminar.c172sp.steam"))
    snapshot = await AircraftAdapter(package, FakeGateway()).read_snapshot()
    assert snapshot.source == "xpc"
    assert "attitude.pitch_deg" in snapshot.signals
    assert all("sim/" not in key for key in snapshot.signals)


@pytest.mark.asyncio
async def test_adapter_accepts_observed_starter_rebound_but_rejects_invalid_rpm() -> None:
    package = AircraftPackage.load(Path("configs/aircraft/xplane11.laminar.c172sp.steam"))
    rebound = await AircraftAdapter(package, StarterReboundGateway(-14.35)).read_snapshot()
    invalid = await AircraftAdapter(package, StarterReboundGateway(-101.0)).read_snapshot()
    assert "engine.rpm" not in rebound.stale_signals
    assert "engine.rpm" in invalid.stale_signals


def test_aircraft_package_contains_perception_and_affordances() -> None:
    package = AircraftPackage.load(Path("configs/aircraft/xplane11.laminar.c172sp.steam"))
    assert package.cockpit_layout["regions"]
    assert package.perceptual_objects
    assert package.motor_affordances["controls"]
    assert package.visual_scan_regions["strategies"]
