from pathlib import Path

import pytest

from digital_pilot.control.lateral_state import number, on_ground
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.types import AircraftStateSnapshot

ROOT = Path("configs/aircraft/xplane11.laminar.c172sp.steam")


def test_extension_is_opt_in_hashed_and_duplicate_safe() -> None:
    original = AircraftPackage.load(ROOT)
    extended = original.with_state_extension(ROOT / "lateral_state.yaml")
    assert len(extended.datarefs) == len(original.datarefs) + 7
    assert original.content_hash != extended.content_hash
    assert not original.capabilities.get("lateral_state")
    old_speed = next(b for b in original.datarefs if b.semantic_signal == "airspeed.indicated_kt")
    new_speed = next(b for b in extended.datarefs if b.semantic_signal == "airspeed.indicated_kt")
    assert old_speed.dataref.endswith("indicated_airspeed2")
    assert new_speed.dataref.endswith("airspeed_kts_pilot")
    with pytest.raises(ValueError, match="Duplicate"):
        extended.with_state_extension(ROOT / "lateral_state.yaml")


@pytest.mark.asyncio
async def test_adapter_preserves_xplane_rate_units() -> None:
    package = AircraftPackage.load(ROOT).with_state_extension(ROOT / "lateral_state.yaml")

    class Gateway:
        async def read_datarefs(self, refs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            return tuple(tuple(map(float, b"C172" + b"\0" * 36)) if ref.endswith("acf_ICAO")
                         else (12.5,) * 3 if ref.endswith("/P") else (0.0,) * 3 for ref in refs)

    snapshot = await AircraftAdapter(package, Gateway()).read_snapshot()
    assert number(snapshot, "rates.roll_deg_s") == 12.5
    assert snapshot.signals["aircraft.icao"] == "C172"


@pytest.mark.asyncio
async def test_other_loaded_aircraft_is_rejected() -> None:
    package = AircraftPackage.load(ROOT).with_state_extension(ROOT / "lateral_state.yaml")

    class Gateway:
        async def read_datarefs(self, refs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            return tuple(tuple(map(float, b"B738" + b"\0" * 36)) if ref.endswith("acf_ICAO")
                         else (0.0,) * 3 for ref in refs)

    with pytest.raises(ValueError, match="ICAO mismatch"):
        await AircraftAdapter(package, Gateway()).read_snapshot()


@pytest.mark.parametrize("value", [None, True, "1", float("nan"), float("inf")])
def test_bad_state_never_becomes_zero(value: object) -> None:
    snapshot = AircraftStateSnapshot(aircraft_id="test", source="fixture", signals={})
    if value is not None:
        snapshot.signals["rates.roll_deg_s"] = value  # type: ignore[assignment]
    with pytest.raises(ValueError):
        number(snapshot, "rates.roll_deg_s")
    with pytest.raises(ValueError):
        on_ground(snapshot)
