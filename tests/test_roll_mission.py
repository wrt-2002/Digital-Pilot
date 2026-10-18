import hashlib
import struct
from pathlib import Path

import pytest
from test_full_mission import _config, _hess_mission_controller, _snapshot
from test_hess_roll import manifest

from digital_pilot.control.roll_config import RollCalibration
from digital_pilot.control.roll_mission import MissionRollChannel
from digital_pilot.full_mission import MissionGuidance, MissionPhaseState


def guidance(phase: MissionPhaseState = MissionPhaseState.CRUISE) -> MissionGuidance:
    return MissionGuidance(
        phase=phase, target_heading_deg=90, target_airspeed_kt=90,
        target_altitude_ft=3000, target_pitch_deg=2, target_roll_deg=0,
        target_throttle=0.55, source_rule_id=f"mission.cykf08.{phase.value.lower()}",
    )


def airborne(sequence: int):
    return _snapshot(sequence, **{
        "airframe.on_ground": False, "altitude.agl_ft": 1800,
        "altitude.msl_ft": 3000, "airspeed.indicated_kt": 90,
        "airspeed.true_kt": 90, "rates.roll_deg_s": 0,
        "aero.sideslip_deg": 0, "ground.speed_mps": 46,
    }).model_copy(update={"simulator_time_s": sequence * 0.1})


def channel(composition: str = "shadow", **kwargs):
    return MissionRollChannel(manifest(composition=composition), context_hash="context",
                              aircraft_id=_config().aircraft_id, **kwargs)


@pytest.mark.parametrize("composition", ["shadow", "direct", "blend", "legacy"])
def test_pitch_yaw_throttle_preserved_with_roll_enabled(composition: str) -> None:
    baseline, extended = _hess_mission_controller(), _hess_mission_controller()
    extended.roll_channel = channel(composition)
    changed = False
    for i in range(1, 41):
        snapshot = airborne(i)
        old, new = [model.compute(guidance(), snapshot, 0.1) for model in (baseline, extended)]
        assert (old.pitch, old.yaw, old.throttle) == (new.pitch, new.yaw, new.throttle)
        assert old.metadata["hess_state"] == new.metadata["hess_state"]
        changed |= new.roll != old.roll
        if composition == "shadow":
            assert old.roll == new.roll
    assert changed == (composition != "shadow")


def test_ground_does_not_require_extended_states() -> None:
    model = _hess_mission_controller()
    model.roll_channel = channel()
    result = model.compute(guidance(MissionPhaseState.PREFLIGHT), _snapshot(), 0.1)
    assert result.metadata["hess_roll"]["active"] is False


def test_direct_roll_cannot_inherit_pitch_live_approval() -> None:
    model = _hess_mission_controller(live_write_approved=True)
    assert model.live_write_ready
    model.roll_channel = channel("direct")
    assert not model.live_write_ready
    model.roll_channel = channel("shadow")
    assert model.live_write_ready


def test_calibration_bound_to_configuration_aircraft_and_evidence(tmp_path: Path) -> None:
    evidence = tmp_path / "identification.json"
    evidence.write_text('{"source":"test_fixture"}', encoding="utf-8")
    pending = channel("direct")
    calibration = RollCalibration(
        calibration_id="fixture-only", aircraft_id=_config().aircraft_id,
        aircraft_package_hash="a" * 64, aircraft_file_sha256="b" * 64,
        controller_hash=pending.configuration_hash, evidence_path=str(evidence),
        evidence_sha256=hashlib.sha256(evidence.read_bytes()).hexdigest(),
        minimum_tas_kt=60, maximum_tas_kt=110,
    )
    ready = channel("direct", calibration=calibration, live_approved=True,
                    aircraft_package_hash="a" * 64, aircraft_file_hash="b" * 64)
    assert ready.live_ready
    with pytest.raises(ValueError, match="calibration"):
        channel("blend", calibration=calibration, live_approved=True,
                aircraft_package_hash="a" * 64, aircraft_file_hash="b" * 64)
    evidence.write_text("changed", encoding="utf-8")
    assert not ready.live_ready


def test_roll_reset_clears_authority_and_delay() -> None:
    roll = channel("direct")
    roll.prepare(guidance(), airborne(1), 0.1)
    roll.reset()
    assert roll.hess.previous is None
    assert roll.composer.authority == 0
    assert roll.guide.reference is None


@pytest.mark.asyncio
async def test_mission_roll_reaches_correct_xpc_ctrl_field(monkeypatch) -> None:
    from test_flight_control import _authorization

    from digital_pilot.flight_control import (
        ControlledFlightXpcGateway,
        FlightControlAuthorityManager,
    )

    model = _hess_mission_controller()
    model.roll_channel = channel("direct")
    for i in range(1, 41):
        output = model.compute(guidance(), airborne(i), .1)
    assert output.roll != 0
    manager = FlightControlAuthorityManager()
    manager.request_lease(_authorization(), "G12", ttl_s=1, max_writes=1)
    gateway = ControlledFlightXpcGateway(manager.manager_id)
    packets = []
    monkeypatch.setattr(gateway, "_write_packet_sync", packets.append)
    await gateway.write_controls(manager.issue_permit(output), output)
    axes = struct.unpack_from("<4f", packets[0], 5)
    assert axes == pytest.approx((output.pitch, output.roll, output.yaw, output.throttle))
