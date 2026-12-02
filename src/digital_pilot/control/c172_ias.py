"""The C172SP pilot's low-speed indication and AST control airspeed."""

from digital_pilot.control.lateral_state import number
from digital_pilot.types import AircraftStateSnapshot

C172_STEAM_ID = "xplane11.laminar.c172sp.steam"
C172_STEAM_TOKEN = f"{C172_STEAM_ID}:C172"
IAS = "airspeed.indicated_kt"
PILOT_CAS = "airspeed.pilot_calibrated_kt"
IAS_OVERRIDE = "airspeed.instrument_override"
AIR_DATA_FAULTS = {
    "airspeed.pitot_blockage": "sim/operation/failures/rel_pitot",
    "airspeed.static_blockage": "sim/operation/failures/rel_static",
    "airspeed.static_error": "sim/operation/failures/rel_static1_err",
    "airspeed.pitot_ice": "sim/flightmodel/failures/pitot_ice",
}
C172_AIR_DATA_OBSERVATIONS = {
    PILOT_CAS: "sim/cockpit2/gauges/indicators/calibrated_airspeed_kts_pilot",
    IAS_OVERRIDE: "sim/operation/override/override_ias",
    **AIR_DATA_FAULTS,
}


def assert_healthy_air_data(snapshot: AircraftStateSnapshot) -> None:
    if any(number(snapshot, key) != 0.0 for key in AIR_DATA_FAULTS):
        raise ValueError("C172SP pitot/static failure or icing is present")


def ast_control_ias(snapshot: AircraftStateSnapshot, *, ground_takeoff: bool) -> float:
    """Interpret the stock C172SP gauge's negative region for takeoff roll only."""
    raw = number(snapshot, IAS)
    if raw >= 0.0:
        return raw
    if (
        snapshot.aircraft_id != C172_STEAM_ID
        or snapshot.aircraft_identity_token != C172_STEAM_TOKEN
        or not ground_takeoff
        or snapshot.signals.get("airframe.on_ground") is not True
        or snapshot.signals.get("simulator.paused") is not False
        or {"airframe.on_ground", "simulator.paused"}.intersection(snapshot.stale_signals)
    ):
        raise ValueError("Negative IAS outside the C172SP ground takeoff window")
    assert_healthy_air_data(snapshot)
    cas = number(snapshot, PILOT_CAS)
    if (
        number(snapshot, IAS_OVERRIDE) != 1.0
        or not 0.0 <= cas < 21.0 / 1.3
        or abs(raw - (1.3 * cas - 21.0)) > 0.10
    ):
        raise ValueError("Negative IAS does not match the healthy C172SP instrument model")
    return 0.0
