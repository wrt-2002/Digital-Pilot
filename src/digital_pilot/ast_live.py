"""Single-site, RUN_ID-bound AST 1A simulation and ground actuation calibration."""

from __future__ import annotations

import asyncio
import math
import statistics
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from digital_pilot.ast_presim import BenchmarkController
from digital_pilot.control.c172_ias import (
    C172_AIR_DATA_OBSERVATIONS,
    C172_STEAM_ID,
    C172_STEAM_TOKEN,
    assert_healthy_air_data,
    ast_control_ias,
)
from digital_pilot.control.energy_inceptor import PulsedEnergyInceptorConfig
from digital_pilot.control.four_axis_spm import (
    FourAxisPilotController,
    FourAxisScheduleOverride,
    FourAxisSPMConfig,
)
from digital_pilot.control.hess_config import HessModelManifest, HessPitchMapping
from digital_pilot.control.hess_yaw import HessYawConfig, HessYawMapping
from digital_pilot.control.lateral_guidance import clip
from digital_pilot.control.lateral_state import number, wrapped_degrees
from digital_pilot.control.perceptual_gate import PerceptualChannelConfig, PerceptualGateConfig
from digital_pilot.control.roll_config import HessRollManifest, LateralIntent
from digital_pilot.flight_control import (
    PLANEPATH_OVERRIDE_DATAREF,
    ControlledFlightGateway,
    FlightControlAuthorityManager,
    FlightControlIntent,
    FlightEnvelopeSupervisor,
    SignalBand,
    control_values,
    planepath_override_values,
)
from digital_pilot.full_mission import FullMissionConfig, MissionGuidance, MissionPhaseState
from digital_pilot.provenance import FlightWriteAuthorization
from digital_pilot.simulator.xpc import StateGateway
from digital_pilot.types import AircraftStateSnapshot, ControlOutput, FrozenModel

CONTROLS = {
    "pitch": "sim/joystick/yoke_pitch_ratio",
    "roll": "sim/joystick/yoke_roll_ratio",
    "yaw": "sim/joystick/yoke_heading_ratio",
    "throttle": "sim/cockpit2/engine/actuators/throttle_ratio",
}
PAUSE = "sim/time/paused"
PAUSE_TOGGLE = "sim/operation/pause_toggle"
RESET_FLIGHT = "sim/operation/reset_flight"
AstOperation = Literal[
    "reset",
    "reset_1B",
    "reset_2A",
    "reset_2B",
    "reset_2B_LANDING",
    "calibration",
    "1A",
    "1B",
    "2A",
    "2B",
    "2B_LANDING",
]
CROSSWIND_LIMIT_KT = 13.0
TAKEOFF_CROSSWIND_PRESET_KT = 9.0
TAKEOFF_CROSSWIND_RELATIVE_DEG = 90.0
BRAKE = "sim/cockpit2/controls/parking_brake_ratio"
SERVOS = "sim/cockpit2/autopilot/servos_on"
JOYSTICK_OVERRIDE = "sim/operation/override/override_joystick"
SAMPLE_PERIOD_S = 0.10
MAXIMUM_GAP_S = 0.30
READBACK_TOLERANCE = 0.035
MAX_CROSS_TRACK_M = 12.0
SURFACES = {
    "pitch": "sim/flightmodel2/wing/elevator1_deg",
    "roll": "sim/flightmodel2/wing/aileron1_deg",
    "yaw": "sim/flightmodel2/wing/rudder1_deg",
    "rpm": "sim/cockpit2/engine/indicators/engine_speed_rpm",
}
OBSERVATIONS = {
    **C172_AIR_DATA_OBSERVATIONS,
    "ast.wind_speed_kt": "sim/cockpit2/gauges/indicators/wind_speed_kts",
    "ast.wind_heading_deg_mag": "sim/cockpit2/gauges/indicators/wind_heading_deg_mag",
    "ast.override_joystick": JOYSTICK_OVERRIDE,
    **{
        f"ast.override_joystick_{axis}": f"{JOYSTICK_OVERRIDE}_{axis}"
        for axis in ("pitch", "roll", "heading")
    },
}


class AstAuthorization(FlightWriteAuthorization):
    allowed_stages: tuple[Literal["G12", "G13", "G14"], ...] = ("G12",)
    operation: AstOperation

    @property
    def expected_text(self) -> str:
        return (
            f"ARM {self.run_id} AST {self.operation} CYKF 26 "
            "DESKTOP ISOLATED CONTROLS_NEUTRAL OPERATOR_MONITORING ESTOP_READY"
        )

    @property
    def valid(self) -> bool:
        return (
            (
                (self.basis == "explicit_current_message" and self.exact_text == self.expected_text)
                or (
                    self.basis == "standing_instruction"
                    and self.standing_instruction == self.expected_text
                )
            )
            and self.scene.all_confirmed
            and self.scene.aircraft_id == self.aircraft_id == C172_STEAM_ID
            and self.scene.airport_icao == "CYKF"
            and self.scene.runway_id == "26"
            and self.scene.scenario_id == f"AST_{self.operation}"
            and self.allowed_stages == ("G12",)
            and 0 <= (datetime.now(UTC) - self.received_at).total_seconds() <= 3600
        )


class AstFingerprint(FrozenModel):
    controller_sha256: str
    aircraft_package_sha256: str
    aircraft_sha256: str
    ias_lua_sha256: str
    xplane_sha256: str
    xpc_plugin_sha256: str
    mission_sha256: str
    git_commit_sha: str
    harness_sha256: str


class AstCalibration(FrozenModel):
    run_id: str
    fingerprint: AstFingerprint
    safe_release_verified: Literal[True]
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    readback_max_error: dict[str, float]
    surface_response: dict[str, tuple[float, ...]]
    throttle_rpm_increase: float = Field(gt=50.0, allow_inf_nan=False)


def load_mission(root: Path) -> FullMissionConfig:
    original = FullMissionConfig.load(
        root / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml"
    )
    runway = original.runway
    return original.model_copy(
        update={
            "runway": runway.model_copy(
                update={
                    "runway_id": "26",
                    "threshold_lat_deg": runway.far_end_lat_deg,
                    "threshold_lon_deg": runway.far_end_lon_deg,
                    "far_end_lat_deg": runway.threshold_lat_deg,
                    "far_end_lon_deg": runway.threshold_lon_deg,
                    "magnetic_heading_deg": (runway.magnetic_heading_deg + 180.0) % 360.0,
                }
            ),
        }
    )


def load_controller(root: Path) -> FourAxisSPMConfig:
    pitch = HessModelManifest.load(root / "configs/control_models/hess/manifest.yaml")
    params = pitch.resolve_parameters(
        profile_id="ast-1a",
        profile_version="1.0.0",
        skill_level="nominal",
    )
    roll = HessRollManifest.load(
        root / "configs/control_models/hess_roll/c172-bank-identified.yaml"
    )
    return FourAxisSPMConfig(
        pitch_parameters=params,
        pitch_mapping=HessPitchMapping(
            pitch_gain_ratio_per_n=0.10,
            pitch_sign=1,
            pitch_rate_limit_per_s=0.35,
        ),
        roll_manifest=roll,
        yaw_config=HessYawConfig(
            parameters=params,
            mapping=HessYawMapping(gain_ratio_per_n=0.10, sign=1),
            output_rate_per_s=0.50,
        ),
        energy_config=PulsedEnergyInceptorConfig(),
        perceptual_gate=PerceptualGateConfig(
            channels={
                "pitch": PerceptualChannelConfig(deadband=0.10),
                "roll": PerceptualChannelConfig(deadband=0.10),
                "yaw": PerceptualChannelConfig(deadband=0.10),
                "airspeed": PerceptualChannelConfig(deadband=0.25),
            }
        ),
    )


def runway_position(
    mission: FullMissionConfig, snapshot: AircraftStateSnapshot
) -> tuple[float, float]:
    return mission.runway.to_runway_frame(
        number(snapshot, "position.latitude_deg"), number(snapshot, "position.longitude_deg")
    )


def initial_climb_bank_reference(
    mission: FullMissionConfig,
    snapshot: AircraftStateSnapshot,
    cross_track_m: float,
) -> float:
    """Demand right bank for left-of-runway position or leftward drift."""
    runway_true = math.radians(mission.runway.true_heading_deg)
    east_mps = number(snapshot, "velocity.local_x_mps")
    south_mps = number(snapshot, "velocity.local_z_mps")
    # RunwayGeometry uses positive cross track to the left of the centerline.
    leftward_mps = -east_mps * math.cos(runway_true) - south_mps * math.sin(runway_true)
    rightward_acceleration = 0.10 * cross_track_m + 0.64 * leftward_mps
    return clip(math.degrees(math.atan2(rightward_acceleration, 9.80665)), 12.0)


def verify_common(
    snapshot: AircraftStateSnapshot,
    *,
    allow_paused: bool = False,
    maximum_wind_kt: float = 0.5,
) -> None:
    if snapshot.aircraft_identity_token != C172_STEAM_TOKEN:
        raise ValueError("Laminar C172SP identity changed")
    if snapshot.stale_signals:
        raise ValueError(f"Stale aircraft signals: {sorted(snapshot.stale_signals)}")
    paused = snapshot.signals.get("simulator.paused")
    if not isinstance(paused, bool) or (paused and not allow_paused):
        raise ValueError("Simulator pause state disallows the requested operation")
    if snapshot.signals.get("automation.autopilot_engaged") is not False:
        raise ValueError("Autopilot is active or unavailable")
    if not 0.0 <= number(snapshot, "ast.wind_speed_kt") <= maximum_wind_kt:
        raise ValueError("Wind is outside the verified scenario envelope")
    if any(number(snapshot, key) != 0 for key in OBSERVATIONS if key.startswith("ast.override_")):
        raise ValueError("Joystick override is already active")
    if number(snapshot, "simulator.planepath_override") != 0:
        raise ValueError("Flight model position override is active")
    if snapshot.signals.get("engine.running") is not True:
        raise ValueError("Engine is not running")
    assert_healthy_air_data(snapshot)


def verify_start(
    mission: FullMissionConfig,
    snapshot: AircraftStateSnapshot,
    *,
    allow_paused: bool = False,
    settling_reset: bool = False,
    maximum_wind_kt: float = 0.5,
) -> None:
    verify_common(snapshot, allow_paused=allow_paused, maximum_wind_kt=maximum_wind_kt)
    along, cross = runway_position(mission, snapshot)
    if not -10.0 <= along <= 60.0 or abs(cross) > 6.0:
        raise ValueError("C172SP must be near the CYKF 26 threshold and centerline")
    if (
        abs(
            wrapped_degrees(
                mission.runway.true_heading_deg, number(snapshot, "navigation.heading_true_deg")
            )
        )
        > 4.0
    ):
        raise ValueError("C172SP is not aligned with CYKF 26")
    grounded = snapshot.signals.get("airframe.on_ground") is True
    safe_to_settle = (
        settling_reset
        and snapshot.signals["simulator.paused"] is True
        and abs(number(snapshot, "altitude.agl_ft")) <= 5.0
        and abs(number(snapshot, "velocity.local_y_mps")) <= 0.2
    )
    if (
        (not grounded and not safe_to_settle)
        or number(snapshot, "controls.parking_brake_ratio") < 0.95
        or number(snapshot, "ground.speed_mps") > 0.2
        or number(snapshot, "wing.flap_ratio") > 0.02
        or any(
            abs(number(snapshot, f"pilot_input.{axis}")) > 0.02 for axis in ("pitch", "roll", "yaw")
        )
        or number(snapshot, "engine.throttle_ratio") > 0.02
    ):
        raise ValueError("Start requires a stationary, braked, clean, neutral C172SP at idle")
    if snapshot.signals["simulator.paused"] is False:
        ast_control_ias(snapshot, ground_takeoff=True)


async def read_finite(reader: StateGateway, refs: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
    rows = await reader.read_datarefs(refs)
    if len(rows) != len(refs) or any(not row or not all(map(math.isfinite, row)) for row in rows):
        raise RuntimeError("Independent readback is incomplete or nonfinite")
    return rows


async def release_snapshot(reader: StateGateway) -> dict[str, Any]:
    refs = (PAUSE, PLANEPATH_OVERRIDE_DATAREF, SERVOS, *CONTROLS.values(), BRAKE)
    paused, override, ap, pitch, roll, yaw, throttle, brake = await read_finite(reader, refs)
    if len(override) != 20:
        raise RuntimeError("Expected a complete 20-element planepath readback")
    return {
        "utc": datetime.now(UTC).isoformat(),
        "paused": paused[0] == 1.0,
        "override_planepath": list(override),
        "autopilot": ap[0] != 0.0,
        "controls": dict(zip(CONTROLS, (pitch[0], roll[0], yaw[0], throttle[0]), strict=True)),
        "parking_brake_ratio": brake[0],
    }


def approved_envelope(
    config: FourAxisSPMConfig, *, minimum_vertical_speed_fpm: float = -600.0
) -> FlightEnvelopeSupervisor:
    source = "CYKF staged controls and installed C172 AST"
    bands = {
        "attitude.pitch_deg": SignalBand(minimum=-10, maximum=18, unit="deg", source_key=source),
        "attitude.roll_deg": SignalBand(minimum=-20, maximum=20, unit="deg", source_key=source),
        "vertical_speed.fpm": SignalBand(
            minimum=minimum_vertical_speed_fpm, maximum=1600, unit="fpm", source_key=source
        ),
    }
    spec = {
        "pitch": (config.pitch_mapping.pitch_limit, 0.35),
        "roll": (config.roll_manifest.execution.output_limit, 0.40),
        "yaw": (config.yaw_config.output_limit, 0.50),
        "throttle": (1.0, config.energy_config.lever_slewing_rate_per_s),
    }
    outputs = {
        axis: SignalBand(
            minimum=0.0 if axis == "throttle" else -amplitude,
            maximum=amplitude,
            unit="ratio",
            source_key=source,
            max_rate_per_s=rate + 1e-6,
        )
        for axis, (amplitude, rate) in spec.items()
    }
    return FlightEnvelopeSupervisor(
        bands,
        outputs,
        max_snapshot_age_s=MAXIMUM_GAP_S,
        max_sim_time_step_s=MAXIMUM_GAP_S,
    )


class AstExercise:
    """Use a restricted subset of the staged-flight authority and XPC gateway."""

    def __init__(
        self,
        mission: FullMissionConfig,
        config: FourAxisSPMConfig,
        authority: FlightControlAuthorityManager,
        gateway: ControlledFlightGateway,
        reader: StateGateway,
        snapshot_reader: Callable[[], Awaitable[AircraftStateSnapshot]],
        audit: Callable[[dict[str, Any]], None],
        run_id: str,
        benchmark: BenchmarkController | None = None,
    ) -> None:
        self.benchmark = benchmark
        self.mission = mission
        self.config = config
        self.authority = authority
        self.gateway = gateway
        self.reader = reader
        self.snapshot_reader = snapshot_reader
        self.audit = audit
        self.run_id = run_id
        self.last_command: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
        self.control_writes = 0
        self.verified_writes = 0
        self.max_error = dict.fromkeys(CONTROLS, 0.0)
        self.latest_snapshot: AircraftStateSnapshot | None = None

    async def snapshot(self) -> AircraftStateSnapshot:
        value = await self.snapshot_reader()
        self.latest_snapshot = value
        self.audit({"event": "observation", "snapshot": value.model_dump(mode="json")})
        return value

    async def send(
        self,
        output: ControlOutput,
        snapshot: AircraftStateSnapshot,
        phase: str,
        values: dict[str, Any] | None = None,
    ) -> None:
        expected = control_values(output)
        self.audit(
            {
                "event": "write_intent",
                "phase": phase,
                "command": expected,
                "snapshot_sequence": snapshot.sequence,
                "controller": output.control_model_id,
                "trace": output.metadata,
                **(values or {}),
            }
        )
        permit = self.authority.issue_permit(output)
        await self.gateway.write_controls(permit, output)
        self.control_writes += 1
        self.audit(
            {
                "event": "write_sent",
                "phase": phase,
                "command": expected,
                "snapshot_sequence": snapshot.sequence,
                "permit_id": permit.permit_id,
            }
        )
        await asyncio.sleep(0.035)
        rows = await read_finite(self.reader, (*CONTROLS.values(), PLANEPATH_OVERRIDE_DATAREF))
        if rows[-1] != planepath_override_values(False):
            raise RuntimeError("Unexpected position override after CTRL write")
        actual = tuple(row[0] for row in rows[:-1])
        errors = tuple(abs(b - a) for a, b in zip(expected, actual, strict=True))
        self.audit(
            {
                "event": "independent_readback",
                "phase": phase,
                "command": expected,
                "actual": actual,
                "abs_error": errors,
                "snapshot_sequence": snapshot.sequence,
                "permit_id": permit.permit_id,
            }
        )
        for axis, error in zip(CONTROLS, errors, strict=True):
            self.max_error[axis] = max(self.max_error[axis], error)
        if max(errors) > READBACK_TOLERANCE:
            raise RuntimeError(f"Four-axis readback mismatch: expected={expected}, actual={actual}")
        self.last_command = actual
        self.verified_writes += 1

    def verify_pilot(self, snapshot: AircraftStateSnapshot) -> None:
        for index, axis in enumerate(("pitch", "roll", "yaw")):
            observed = number(snapshot, f"pilot_input.{axis}")
            if min(abs(observed), abs(observed - self.last_command[index])) > 0.05:
                raise RuntimeError(f"Physical inceptor conflict on {axis}")
        throttle = number(snapshot, "engine.throttle_ratio")
        if abs(throttle - self.last_command[3]) > 0.05:
            raise RuntimeError("Throttle readback changed outside the active controller")

    async def set_dataref(self, ref: str, values: tuple[float, ...]) -> None:
        if ref not in {BRAKE, PLANEPATH_OVERRIDE_DATAREF}:
            raise PermissionError("AST may only write parking brake and neutral planepath DataRefs")
        if ref == PLANEPATH_OVERRIDE_DATAREF and values != planepath_override_values(False):
            raise PermissionError("AST may only clear the complete planepath override")
        await self.gateway.write_dataref(
            self.authority.issue_dataref_permit(ref, values), ref, values
        )
        self.audit({"event": "dataref_write", "ref": ref, "values": values})

    async def set_paused(self, paused: bool) -> None:
        """The pause DataRef is read-only on XP11. Toggle once from a verified state."""
        current = (await read_finite(self.reader, (PAUSE,)))[0]
        if len(current) != 1 or current[0] not in (0.0, 1.0):
            raise RuntimeError("Invalid initial pause readback")
        if bool(current[0]) is paused:
            self.audit({"event": "pause_verified", "paused": paused, "command_sent": False})
            return
        permit = self.authority.issue_command_permit(PAUSE_TOGGLE, "once")
        await self.gateway.write_command(permit, PAUSE_TOGGLE, "once")
        self.audit({"event": "command_write", "command": PAUSE_TOGGLE, "target_paused": paused})
        deadline = time.monotonic() + MAXIMUM_GAP_S
        while time.monotonic() < deadline:
            await asyncio.sleep(0.05)
            row = (await read_finite(self.reader, (PAUSE,)))[0]
            if row == (float(paused),):
                self.audit({"event": "pause_verified", "paused": paused, "command_sent": True})
                return
        raise RuntimeError("Pause command did not read back")

    async def ensure_running(self, *, maximum_wind_kt: float = 0.5) -> None:
        snapshot = await self.snapshot()
        verify_start(self.mission, snapshot, allow_paused=True, maximum_wind_kt=maximum_wind_kt)
        if snapshot.signals["simulator.paused"] is True:
            await self.set_paused(False)
            snapshot = await self.snapshot()
        verify_start(self.mission, snapshot, maximum_wind_kt=maximum_wind_kt)

    async def set_brake(self, enabled: bool) -> None:
        target = float(enabled)
        await self.set_dataref(BRAKE, (target,))
        await asyncio.sleep(0.05)
        if abs((await read_finite(self.reader, (BRAKE,)))[0][0] - target) > 0.02:
            raise RuntimeError("Parking brake readback mismatch")

    async def release(self) -> dict[str, Any]:
        errors = []
        actions: list[tuple[str, Callable[[], Awaitable[None]]]] = []
        if self.authority.state.value == "ACTIVE":
            try:
                self.authority.begin_abort("AST safety release")
            except PermissionError as error:
                errors.append(str(error))
        if self.authority.state.value == "ABORTING":
            actions = [
                ("pause", lambda: self.set_paused(True)),
                ("neutralize", self._neutral),
                (
                    "clear_planepath",
                    lambda: self.set_dataref(
                        PLANEPATH_OVERRIDE_DATAREF,
                        planepath_override_values(False),
                    ),
                ),
            ]
            if (
                self.latest_snapshot
                and self.latest_snapshot.signals.get("airframe.on_ground") is True
            ):
                actions.append(("parking_brake", lambda: self.set_brake(True)))
            try:
                for name, action in actions:
                    try:
                        await action()
                    except Exception as error:
                        errors.append(f"{name}: {error}")
            finally:
                self.authority.release()
        else:
            errors.append(f"Cleanup authority unavailable: {self.authority.state.value}")
        observations = []
        for _ in range(2):
            await asyncio.sleep(0.10)
            try:
                observations.append(await release_snapshot(self.reader))
            except Exception as error:
                errors.append(f"independent release readback: {error}")
        on_ground = bool(
            self.latest_snapshot and self.latest_snapshot.signals.get("airframe.on_ground") is True
        )
        verified = (
            not errors
            and len(observations) == 2
            and all(
                row["paused"]
                and row["override_planepath"] == list(planepath_override_values(False))
                and not row["autopilot"]
                and all(abs(v) <= 0.02 for v in row["controls"].values())
                and (not on_ground or row["parking_brake_ratio"] >= 0.95)
                for row in observations
            )
        )
        return {
            "run_id": self.run_id,
            "verified": verified,
            "authority": self.authority.state.value,
            "errors": errors,
            "observations": observations,
        }

    async def _neutral(self) -> None:
        neutral = ControlOutput(
            control_model_id="AST_safety_release",
            pitch=0,
            roll=0,
            yaw=0,
            throttle=0,
        )
        await self.gateway.write_controls(self.authority.issue_permit(neutral), neutral)
        self.audit({"event": "safety_neutral_sent", "controls": control_values(neutral)})

    async def verify_crosswind_preset(self) -> None:
        refs = (
            "sim/weather/use_real_weather_bool",
            "sim/weather/wind_speed_kt[0]",
            "sim/weather/wind_direction_degt[0]",
            "sim/weather/shear_speed_kt[0]",
        )
        source, speed, direction, gust = await read_finite(self.reader, refs)
        expected_true = (
            self.mission.runway.true_heading_deg + TAKEOFF_CROSSWIND_RELATIVE_DEG
        ) % 360.0
        if (
            source != (0.0,)
            or abs(speed[0] - TAKEOFF_CROSSWIND_PRESET_KT) > 0.1
            or abs(gust[0] - 2.0) > 0.1
            or abs(wrapped_degrees(expected_true, direction[0])) > 5.0
        ):
            raise RuntimeError("1B requires a verified 9 kt right crosswind and 2 kt native gust")
        self.audit(
            {
                "event": "wind_preset_verified",
                "source": "xplane_manual_weather",
                "base_speed_kt": speed[0],
                "heading_true_deg": direction[0],
                "gust_increment_kt": gust[0],
            }
        )

    async def settle_crosswind(self) -> AircraftStateSnapshot:
        deadline = time.monotonic() + 8.0
        reason = "Weather did not settle at the start"
        while time.monotonic() < deadline:
            snapshot = await self.snapshot()
            try:
                self.verify_crosswind(snapshot)
                return snapshot
            except RuntimeError as error:
                reason = str(error)
            await asyncio.sleep(0.20)
        raise RuntimeError(reason)

    def verify_crosswind(self, snapshot: AircraftStateSnapshot) -> None:
        expected = (self.mission.runway.magnetic_heading_deg + 90.0) % 360.0
        wind_heading = number(snapshot, "ast.wind_heading_deg_mag")
        if abs(wrapped_degrees(expected, wind_heading)) > 12.0:
            raise RuntimeError("1B wind is not from the right of the runway")
        # The weather layer's 9 kt setting is distinct from the effective wind at
        # the airframe. XP11 measured about 4.5 kt on the braked runway checkpoint.
        minimum = 3.0 if number(snapshot, "altitude.agl_ft") < 35.0 else 6.0
        if not minimum <= number(snapshot, "ast.wind_speed_kt") <= 11.5:
            raise RuntimeError("1B effective wind does not match the low-level stimulus")

    async def reset_takeoff(self, *, crosswind: bool = False) -> dict[str, Any]:
        """Restore the simulator's start on the current runway with a bounded permit."""
        wind_limit = CROSSWIND_LIMIT_KT if crosswind else 0.5
        await self.set_paused(True)
        state = await release_snapshot(self.reader)
        if (
            not state["paused"]
            or state["override_planepath"] != list(planepath_override_values(False))
            or state["autopilot"]
            or max(map(abs, state["controls"].values())) > 0.02
        ):
            raise PermissionError("Scene reset requires paused, neutral and released controls")
        # An airborne stop releases in place without engaging wheel brakes.
        # Engage them while paused so the restored runway start cannot roll.
        if state["parking_brake_ratio"] < 0.95:
            await self.set_brake(True)
        permit = self.authority.issue_command_permit(RESET_FLIGHT, "once")
        await self.gateway.write_command(permit, RESET_FLIGHT, "once")
        self.audit({"event": "command_write", "command": RESET_FLIGHT})
        deadline = time.monotonic() + 30.0
        last_error = "No settled state after restarting the scene"
        while time.monotonic() < deadline:
            await asyncio.sleep(0.25)
            try:
                snapshot = await self.snapshot()
                verify_start(
                    self.mission,
                    snapshot,
                    allow_paused=True,
                    settling_reset=True,
                    maximum_wind_kt=wind_limit,
                )
            except (RuntimeError, ValueError) as error:
                last_error = str(error)
                continue
            # X-Plane initializes coordinates and velocity while paused. Tire loads
            # and engine and instrument state settle after physics resumes.
            await self.set_paused(False)
            await asyncio.sleep(2.0)
            settled = await self.snapshot()
            if crosswind:
                await self.verify_crosswind_preset()
                settled = await self.settle_crosswind()
            verify_start(self.mission, settled, maximum_wind_kt=wind_limit)
            along, cross = runway_position(self.mission, settled)
            return {
                "runway_along_m": along,
                "runway_cross_m": cross,
                "normal_physics": True,
                "wind_speed_kt": number(settled, "ast.wind_speed_kt"),
            }
        raise RuntimeError(f"Runway start did not settle: {last_error}")

    async def calibrate(self, *, crosswind: bool = False) -> dict[str, Any]:
        wind_limit = CROSSWIND_LIMIT_KT if crosswind else 0.5
        if crosswind:
            await self.verify_crosswind_preset()
        await self.ensure_running(maximum_wind_kt=wind_limit)
        if crosswind:
            await self.settle_crosswind()
        settled: dict[tuple[str, float], tuple[float, ...]] = {}
        amplitudes = (("pitch", 0.12), ("roll", 0.12), ("yaw", 0.12), ("throttle", 0.18))
        previous_time = None
        for axis, amplitude in amplitudes:
            levels = (
                (0.0, amplitude, -amplitude, 0.0) if axis != "throttle" else (0.0, amplitude, 0.0)
            )
            previous_level = 0.0
            for level in levels:
                measured: list[tuple[float, ...]] = []
                start = time.monotonic()
                ramp_steps = max(1, math.ceil(abs(level - previous_level) / 0.025))
                hold_steps = 16 if axis == "throttle" else 6
                for index in range(ramp_steps + hold_steps):
                    await asyncio.sleep(max(0, start + SAMPLE_PERIOD_S * index - time.monotonic()))
                    snapshot = await self.snapshot()
                    verify_common(snapshot, maximum_wind_kt=wind_limit)
                    sim_time = number(snapshot, "simulator.time_s")
                    if (
                        previous_time is not None
                        and not 0 < sim_time - previous_time <= MAXIMUM_GAP_S
                    ):
                        raise RuntimeError("Calibration simulator clock is discontinuous")
                    previous_time = sim_time
                    self.verify_pilot(snapshot)
                    if (
                        snapshot.signals.get("airframe.on_ground") is not True
                        or number(snapshot, "ground.speed_mps") > 0.2
                        or number(snapshot, "controls.parking_brake_ratio") < 0.95
                    ):
                        raise RuntimeError(
                            "Ground calibration lost the stationary braked checkpoint"
                        )
                    value = previous_level + (level - previous_level) * min(
                        1, (index + 1) / ramp_steps
                    )
                    commands = dict.fromkeys(CONTROLS, 0.0)
                    commands[axis] = value
                    await self.send(
                        ControlOutput(
                            control_model_id="AST_ground_calibration",
                            pitch=commands["pitch"],
                            roll=commands["roll"],
                            yaw=commands["yaw"],
                            throttle=commands["throttle"],
                        ),
                        snapshot,
                        f"calibration_{axis}",
                        {"level": level, "command_axis": axis},
                    )
                    rows = await read_finite(self.reader, tuple(SURFACES.values()))
                    if any(len(row) != 32 for row in rows[:3]):
                        raise RuntimeError("Incomplete 32-element control surface readback")
                    response = dict(zip(SURFACES, rows, strict=True))
                    self.audit(
                        {
                            "event": "calibration_response",
                            "axis": axis,
                            "target": level,
                            "response": response,
                            "snapshot_sequence": snapshot.sequence,
                        }
                    )
                    if index >= ramp_steps + hold_steps - 4:
                        measured.append(
                            response["rpm"][:1] if axis == "throttle" else response[axis]
                        )
                if axis != "throttle" or level != 0.0 or (axis, 0.0) not in settled:
                    settled[axis, level] = tuple(
                        statistics.median(column) for column in zip(*measured, strict=True)
                    )
                previous_level = level
        response_diff = {
            axis: tuple(
                plus - minus
                for plus, minus in zip(
                    settled[axis, amplitude],
                    settled[axis, -amplitude],
                    strict=True,
                )
            )
            for axis, amplitude in amplitudes
            if axis != "throttle"
        }
        if any(max(map(abs, row)) < 0.5 for row in response_diff.values()):
            raise RuntimeError("A signed primary-axis pulse did not actuate its surface")
        rpm_increase = settled["throttle", 0.18][0] - settled["throttle", 0.0][0]
        if rpm_increase <= 50.0:
            raise RuntimeError("Throttle pulse did not increase engine RPM")
        return {"surface_response": response_diff, "throttle_rpm_increase": rpm_increase}

    async def takeoff(self, authorization: AstAuthorization) -> dict[str, Any]:
        controller = self.benchmark or FourAxisPilotController(self.config)
        envelope = approved_envelope(self.config)
        mission, targets = self.mission, self.mission.targets
        phase = MissionPhaseState.TAKEOFF_ROLL
        saw_liftoff = False
        max_cross = 0.0
        max_beta = 0.0
        max_ground_air_angle = 0.0
        recent_climb = []
        previous_time = None
        phase_started = None
        crosswind = authorization.operation == "1B"
        nominal_right_crosswind_kt = (
            TAKEOFF_CROSSWIND_PRESET_KT * math.sin(math.radians(TAKEOFF_CROSSWIND_RELATIVE_DEG))
            if crosswind
            else 0.0
        )
        wind_limit = CROSSWIND_LIMIT_KT if crosswind else 0.5
        if crosswind:
            await self.verify_crosswind_preset()
        await self.ensure_running(maximum_wind_kt=wind_limit)
        if crosswind:
            await self.settle_crosswind()
        await self.set_brake(False)
        start = time.monotonic()
        wind_observed = []
        for index in range(650):
            await asyncio.sleep(max(0, start + SAMPLE_PERIOD_S * index - time.monotonic()))
            snapshot = await self.snapshot()
            verify_common(snapshot, maximum_wind_kt=wind_limit)
            self.verify_pilot(snapshot)
            clock = number(snapshot, "simulator.time_s")
            dt = SAMPLE_PERIOD_S if previous_time is None else clock - previous_time
            if not 0 < dt <= MAXIMUM_GAP_S:
                raise RuntimeError(f"AST XPC/sample continuity lost: dt={dt:.3f} s")
            previous_time = clock
            if crosswind:
                self.verify_crosswind(snapshot)
                wind_observed.append(number(snapshot, "ast.wind_speed_kt"))
            ground = snapshot.signals["airframe.on_ground"] is True
            agl = number(snapshot, "altitude.agl_ft")
            ias = ast_control_ias(snapshot, ground_takeoff=phase is MissionPhaseState.TAKEOFF_ROLL)
            along, cross = runway_position(mission, snapshot)
            heading_error = wrapped_degrees(
                mission.runway.magnetic_heading_deg,
                number(snapshot, "navigation.heading_deg"),
            )
            max_cross = max(max_cross, abs(cross))
            beta = abs(number(snapshot, "aero.sideslip_deg"))
            if ground:
                max_ground_air_angle = max(max_ground_air_angle, beta)
                if number(snapshot, "ground.speed_mps") >= 8.0:
                    track_error = wrapped_degrees(
                        mission.runway.true_heading_deg,
                        number(snapshot, "navigation.track_true_deg"),
                    )
                    if abs(track_error) > targets.maximum_runway_heading_error_deg:
                        raise RuntimeError(
                            f"Runway ground-track angle exceeded: {track_error:.2f} deg"
                        )
            else:
                max_beta = max(max_beta, beta)
                if beta > 10.0:
                    raise RuntimeError(f"Airborne sideslip envelope exceeded: {beta:.2f} deg")
            if (
                abs(cross) >= MAX_CROSS_TRACK_M
                or abs(heading_error) >= targets.maximum_runway_heading_error_deg
            ):
                raise RuntimeError(
                    f"Runway envelope exceeded: cross={cross:.2f} m, "
                    f"heading={heading_error:.2f} deg"
                )
            if ground and not -10 <= along < mission.runway.length_m - 150:
                raise RuntimeError(f"Ground roll outside available runway: along={along:.1f} m")
            if ias > targets.maximum_normal_airspeed_kt or (
                not ground and ias < targets.minimum_airborne_airspeed_kt
            ):
                raise RuntimeError(f"Aircraft airspeed outside AST 1A envelope: {ias:.2f} kt")
            if saw_liftoff and ground:
                raise RuntimeError("Aircraft touched down after liftoff")
            if (
                ground
                and phase is MissionPhaseState.TAKEOFF_ROLL
                and ias >= targets.rotation_speed_kt
            ):
                phase = MissionPhaseState.ROTATE
                phase_started = clock
            if not ground:
                if phase is MissionPhaseState.TAKEOFF_ROLL:
                    raise RuntimeError("Uncommanded liftoff before rotation")
                if not saw_liftoff:
                    self.audit({"event": "liftoff", "sequence": snapshot.sequence, "ias_kt": ias})
                saw_liftoff = True
                phase = MissionPhaseState.INITIAL_CLIMB
            elif phase_started is not None and clock - phase_started > 12.0:
                raise RuntimeError("Aircraft failed to lift off after rotation")
            climb = number(snapshot, "vertical_speed.fpm")
            recent_climb.append(climb)
            recent_climb = recent_climb[-10:]
            metrics = {
                "ias_kt": ias,
                "agl_ft": agl,
                "climb_fpm": climb,
                "along_m": along,
                "cross_track_m": cross,
                "heading_error_deg": heading_error,
            }
            heading_target = mission.runway.magnetic_heading_deg
            right_crosswind_kt = nominal_right_crosswind_kt if ground else 0.0
            if ground and crosswind:
                track_error = (
                    wrapped_degrees(
                        mission.runway.true_heading_deg,
                        number(snapshot, "navigation.track_true_deg"),
                    )
                    if number(snapshot, "ground.speed_mps") >= 5.0
                    else 0.0
                )
                intercept = clip(0.65 * cross + 0.6 * track_error, 6.0)
                heading_target = (
                    heading_target + intercept - 0.8 * number(snapshot, "rates.yaw_deg_s")
                ) % 360.0
            guidance = MissionGuidance(
                phase=phase,
                target_heading_deg=heading_target,
                target_airspeed_kt=(
                    targets.climb_speed_kt if saw_liftoff else targets.rotation_speed_kt
                ),
                target_altitude_ft=None,
                target_pitch_deg=(
                    0.0 if phase is MissionPhaseState.TAKEOFF_ROLL else targets.rotation_pitch_deg
                ),
                target_roll_deg=0,
                target_throttle=1,
                source_rule_id="ast_1a_takeoff",
            )
            lateral = LateralIntent(mode="wings_level")
            if ground and crosswind:
                ground_lean = (
                    0.8 * right_crosswind_kt * max(0.0, 1.0 - ias / targets.rotation_speed_kt)
                )
                lateral = LateralIntent(mode="bank_hold", bank_deg=clip(ground_lean, 5.0))
            if not ground:
                lateral = LateralIntent(
                    mode="bank_hold",
                    bank_deg=initial_climb_bank_reference(mission, snapshot, cross),
                )
            if (
                self.benchmark is not None
                and self.benchmark.pilot is None
                and lateral.bank_deg is not None
            ):
                guidance = guidance.model_copy(update={"target_roll_deg": lateral.bank_deg})
            schedule = (
                self.benchmark.schedule(guidance, snapshot, dt, right_crosswind_kt)
                if self.benchmark is not None
                else FourAxisScheduleOverride(crosswind_from_right_kt=right_crosswind_kt)
            )
            output = controller.step(
                guidance,
                snapshot,
                dt,
                lateral_intent=lateral,
                schedule=schedule,
            )
            decision = envelope.review(
                FlightControlIntent(
                    run_id=self.run_id,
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
            await self.send(output, snapshot, phase.value, metrics)
            if (
                saw_liftoff
                and agl >= targets.initial_climb_agl_ft
                and len(recent_climb) == 10
                and min(recent_climb) > 0
            ):
                return {
                    **metrics,
                    "liftoff_verified": True,
                    "max_abs_cross_track_m": max_cross,
                    "max_abs_sideslip_deg": max_beta,
                    "max_ground_relative_air_angle_deg": max_ground_air_angle,
                    "rotation_to_initial_climb": True,
                    **(
                        {"measured_wind_kt": [min(wind_observed), max(wind_observed)]}
                        if wind_observed
                        else {}
                    ),
                }
        raise RuntimeError("AST 1A did not complete within its 65-second window")
