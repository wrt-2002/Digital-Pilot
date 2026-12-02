"""Bounded simulator-only lateral experiments with the existing Hess pitch channel."""

from __future__ import annotations

import asyncio
import json
import math
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from digital_pilot import behavior
from digital_pilot.control.hess_config import HessModelManifest, HessPitchMapping
from digital_pilot.control.lateral_state import number, on_ground
from digital_pilot.control.mission import HessMissionController
from digital_pilot.control.roll_config import HessRollManifest, RollCalibration, RollContract
from digital_pilot.flight_control import (
    PLANEPATH_OVERRIDE_DATAREF,
    ControlledFlightXpcGateway,
    FlightControlAuthorityManager,
    planepath_override_values,
)
from digital_pilot.full_mission import FullMissionConfig, MissionGuidance, MissionPhaseState
from digital_pilot.navigation_flight import (
    NAVIGATION_ACCEPTANCE,
    NavigationScenario,
    NavigationScenarioConfig,
)
from digital_pilot.provenance import (
    FlightSceneBaseline,
    FlightWriteAuthorization,
    capture_session_fingerprint,
    sha256_file,
)
from digital_pilot.roll_flight_analysis import ROLL_ACCEPTANCE
from digital_pilot.settings import get_settings
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway
from digital_pilot.types import AircraftStateSnapshot, ControlOutput

TURN_LIFT_OBSERVATIONS = {
    "aero.angle_of_attack_deg": "sim/flightmodel/position/alpha",
    "aero.air_density_kg_m3": "sim/weather/rho",
    "airframe.mass_kg": "sim/flightmodel/weight/m_total",
    "aero.aircraft_upward_force_n": "sim/flightmodel/forces/fnrml_aero",
    "aero.aircraft_backward_force_n": "sim/flightmodel/forces/faxil_aero",
    "aero.aircraft_side_force_n": "sim/flightmodel/forces/fside_aero",
    "airframe.normal_g_indicated": "sim/flightmodel/forces/g_nrml",
    "altitude.geometric_msl_m": "sim/flightmodel/position/elevation",
}


class RollFlightTestConfig(RollContract):
    run_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    mode: Literal["identify", "validate", "baseline", "navigation"]
    navigation: NavigationScenarioConfig | None = None
    # None retains the original experiment; zero records the same observations as A/B runs.
    turn_lift_gain_deg_per_g: float | None = None
    altitude_ft: float = Field(default=4000, ge=3500, le=6000)
    airspeed_kt: float = Field(default=90, ge=75, le=105)
    settle_s: float = Field(default=20, ge=10, le=60)
    test_s: float = Field(default=64, ge=8, le=180)
    sample_period_s: float = Field(default=0.1, ge=0.05, le=0.15)
    pulse_amplitude: float = Field(default=0.04, gt=0, le=0.08)
    pulse_segment_s: float = Field(default=1, ge=0.5, le=2)
    bank_targets_deg: tuple[float, ...] = (0, 5, 0, -5, 0, 10, 0, -10)
    bank_hold_s: float = Field(default=8, ge=5, le=30)
    maximum_bank_deg: float = Field(default=22, gt=10, le=25)
    maximum_sideslip_deg: float = Field(default=10, gt=0, le=12)
    maximum_altitude_error_ft: float = Field(default=250, ge=100, le=400)

    @model_validator(mode="after")
    def targets_in_envelope(self) -> RollFlightTestConfig:
        if not self.bank_targets_deg or any(abs(v) > 10 for v in self.bank_targets_deg):
            raise ValueError("Initial live validation targets must stay within +/-10 degrees")
        if (self.mode == "navigation") != (self.navigation is not None):
            raise ValueError("Navigation scenario is required only for navigation mode")
        if (
            self.navigation is not None
            and self.navigation.kind == "heading_hold"
            and abs(
                self.test_s
                - len(self.navigation.heading_offsets_deg) * self.navigation.heading_hold_s
            )
            > 1e-9
        ):
            raise ValueError("Heading trial duration must cover every complete target segment")
        return self


def excitation(elapsed_s: float, config: RollFlightTestConfig) -> float:
    # Symmetric doublet plus recovery; repeated excitation also covers the holdout segment.
    segment = int(elapsed_s / config.pulse_segment_s) % 8
    return config.pulse_amplitude * (0, 1, -1, 0, 0, -1, 1, 0)[segment]


def verify_airborne(snapshot: AircraftStateSnapshot, config: RollFlightTestConfig) -> None:
    if snapshot.stale_signals or snapshot.signals.get("simulator.paused") is not False:
        raise RuntimeError("Stale state or simulator paused during experiment")
    if snapshot.signals.get("automation.autopilot_engaged") is not False:
        raise RuntimeError("Autopilot conflict")
    if on_ground(snapshot) or number(snapshot, "altitude.agl_ft") < 1000:
        raise RuntimeError("Airborne experiment requires AGL >= 1000 ft")
    limits = (
        (abs(number(snapshot, "attitude.roll_deg")), config.maximum_bank_deg, "bank"),
        (abs(number(snapshot, "attitude.pitch_deg")), 15, "pitch"),
        (abs(number(snapshot, "rates.roll_deg_s")), 30, "roll rate"),
        (abs(number(snapshot, "aero.sideslip_deg")), config.maximum_sideslip_deg, "sideslip"),
        (
            abs(number(snapshot, "altitude.msl_ft") - config.altitude_ft),
            config.maximum_altitude_error_ft,
            "altitude error",
        ),
    )
    for actual, maximum, label in limits:
        if actual > maximum:
            raise RuntimeError(f"Experiment {label} exceeded: {actual:.3f} > {maximum:.3f}")
    if not 65 <= number(snapshot, "airspeed.indicated_kt") <= 120:
        raise RuntimeError("Experiment IAS outside 65..120 kt")
    if number(snapshot, "simulator.planepath_override") != 0:
        raise RuntimeError("Physics override active during flight measurement")


def build_controller(
    root: Path,
    mission: FullMissionConfig,
    package: AircraftPackage,
    config: RollFlightTestConfig,
    roll: HessRollManifest | None = None,
    calibration: RollCalibration | None = None,
) -> HessMissionController:
    pitch = HessModelManifest.load(root / "configs/control_models/hess/manifest.yaml")
    return HessMissionController(
        mission,
        pitch.resolve_parameters(
            profile_id="reference_standard_pilot",
            profile_version="1.0.0",
            skill_level="experienced",
        ),
        HessPitchMapping(pitch_gain_ratio_per_n=0.1, pitch_sign=1),
        control_period_s=config.sample_period_s,
        mission_control=pitch.mission_control,
        live_write_approved=True,
        calibration_id="EXPERIMENTAL-HESS13-CONT-20260927",
        roll_manifest=roll,
        roll_calibration=calibration,
        roll_live_write_approved=calibration is not None,
        aircraft_package_hash=package.content_hash,
        aircraft_file_hash=sha256_file(get_settings().c172sp_acf_path),
        turn_lift_gain_deg_per_g=config.turn_lift_gain_deg_per_g,
    )


class RollFlightExperiment:
    def __init__(
        self,
        root: Path,
        config: RollFlightTestConfig,
        authorization_text: str,
        roll: HessRollManifest | None = None,
        calibration: RollCalibration | None = None,
    ) -> None:
        if not authorization_text.strip():
            raise PermissionError("An explicit user authorization record is required")
        if config.mode not in {"validate", "navigation"} and (
            roll is not None or calibration is not None
        ):
            raise ValueError("Identification/baseline runs must use the original roll path")
        expected_mode = config.navigation.kind if config.navigation else "bank_hold"
        if config.mode in {"validate", "navigation"} and (
            roll is None
            or calibration is None
            or roll.guidance.mode != expected_mode
            or roll.execution.composition != "direct"
        ):
            raise ValueError("Validation requires calibrated direct control matching the scenario")
        self.root, self.config = root, config
        self.directory = root / "test-results/runs" / config.run_id
        if self.directory.exists():
            raise FileExistsError("A live run must use a new RUN_ID")
        self.directory.mkdir(parents=True)
        self.mission = FullMissionConfig.load(
            root / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml"
        )
        package_root = root / "configs/aircraft/xplane11.laminar.c172sp.steam"
        self.package = AircraftPackage.load(package_root).with_state_extension(
            package_root / "lateral_state.yaml"
        )
        self.adapter = AircraftAdapter(
            self.package,
            ReadOnlyXpcGateway(timeout_s=0.5),
            observation_datarefs=(
                TURN_LIFT_OBSERVATIONS if config.turn_lift_gain_deg_per_g is not None else None
            ),
        )
        self.authority = FlightControlAuthorityManager()
        self.gateway = ControlledFlightXpcGateway(self.authority.manager_id, timeout_s=0.5)
        self.controller = build_controller(
            root, self.mission, self.package, config, roll, calibration
        )
        if config.mode in {"validate", "navigation"} and (
            roll is None or calibration is None or not self.controller.live_write_ready
        ):
            raise PermissionError(
                "Closed-loop validation requires matching independent calibration"
            )
        self.roll_channel = self.controller.roll_channel
        self.calibration = calibration
        self.controller.roll_channel = None  # Warm-up uses the unchanged pitch/legacy controller.
        self.authorization_text = authorization_text
        self.events_path = self.directory / "events.jsonl"
        self.control_path = self.directory / "samples.jsonl"
        self.previous_command: ControlOutput | None = None
        self.writes = 0
        self.navigation = NavigationScenario(config.navigation) if config.navigation else None

    def event(self, kind: str, **fields: Any) -> None:
        with self.events_path.open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps(
                    {"event": kind, "utc": datetime.now(UTC).isoformat(), **fields},
                    ensure_ascii=False,
                )
                + "\n"
            )

    async def dref(
        self, name: str, values: tuple[float, ...], *, origin: str = "test_setup",
    ) -> None:
        with behavior.span("discrete", name, origin=origin, target=values):
            await self.gateway.write_dataref(
                self.authority.issue_dataref_permit(name, values), name, values
            )
        self.event("dataref_write", dataref=name, values=values)

    async def pause(self, paused: bool, *, origin: str = "test_setup") -> None:
        with behavior.span("discrete", "simulator.pause", origin=origin, target=paused):
            await self._pause_and_verify(paused)

    async def _pause_and_verify(self, paused: bool) -> None:
        current = await self.adapter.read_snapshot()
        behavior.frame(current)
        if current.signals.get("simulator.paused") is paused:
            behavior.annotation(sent=False, actual=paused)
            return
        command = "sim/operation/pause_toggle"
        await self.gateway.write_command(
            self.authority.issue_command_permit(command, "once"), command, "once"
        )
        for _ in range(20):
            await asyncio.sleep(0.05)
            readback = await self.adapter.read_snapshot()
            behavior.frame(readback)
            if readback.signals.get("simulator.paused") is paused:
                behavior.point("detail", "readback", actual=paused)
                self.event("pause_verified", paused=paused)
                return
        raise RuntimeError("Pause command did not read back")

    async def setup(self) -> AircraftStateSnapshot:
        initial = await self.adapter.read_snapshot()
        behavior.frame(initial)
        if initial.signals.get("engine.running") is not True:
            raise RuntimeError("This experiment requires the C172 engine already running")
        if initial.signals.get("automation.autopilot_engaged") is not False:
            raise RuntimeError("Disable autopilot before a lateral experiment")
        if any(
            abs(number(initial, f"pilot_input.{axis}")) > 0.05 for axis in ("pitch", "roll", "yaw")
        ):
            raise RuntimeError("Existing inceptor input conflicts with experiment ownership")
        self.event("initial_state", snapshot=initial.model_dump(mode="json"))
        scene = FlightSceneBaseline(
            simulator_desktop_only=True,
            aircraft_id=self.mission.aircraft_id,
            airport_icao="CYKF",
            runway_id="08",
            checkpoint_id="cykf.roll.identification.4000ft",
            scenario_id="hess_roll_local_response",
            scenario_version="1.0.0",
            weather_profile_id="observed_calm",
            payload_profile_id="unchanged_recorded",
            center_of_gravity_profile_id="unchanged_recorded",
            failure_profile_id="none",
            multiplayer_disabled=True,
            external_systems_disconnected=True,
            no_control_conflict=True,
            emergency_stop_ready=True,
            operator_monitoring=True,
            emergency_stop_method=f"Create {self.directory / 'STOP'} or interrupt runner",
        )
        if number(initial, "weather.wind_speed_kt") > 1:
            raise RuntimeError("Initial identification requires calm weather")
        authorization = FlightWriteAuthorization(
            run_id=self.config.run_id,
            basis="standing_instruction",
            received_at=datetime.now(UTC),
            allowed_stages=("G12", "G13", "G14"),
            aircraft_id=self.mission.aircraft_id,
            scene=scene,
            standing_instruction=self.authorization_text,
        )
        self.event("authorization", authorization=authorization.model_dump(mode="json"))
        fingerprint = capture_session_fingerprint(
            self.root,
            self.config.run_id,
            scene,
            aircraft_id=self.mission.aircraft_id,
            aircraft_package_version=self.package.version,
            test_mode="roll_experiment",
            random_seed=84,
        )
        (self.directory / "fingerprint.json").write_text(
            fingerprint.model_dump_json(indent=2), encoding="utf-8"
        )
        self.authority.request_lease(authorization, "G12", ttl_s=360, max_writes=10000)
        await self.pause(True)
        await self.dref(PLANEPATH_OVERRIDE_DATAREF, planepath_override_values(True))
        await self.dref("sim/cockpit2/controls/parking_brake_ratio", (0.0,))
        await self.dref("sim/cockpit2/controls/flap_ratio", (0.0,))
        await self.dref("sim/cockpit2/engine/actuators/throttle_ratio", (0.55,))
        true_heading = (
            self.config.navigation.initial_true_heading_deg
            if self.config.navigation
            else self.mission.runway.true_heading_deg
        )
        position = (
            self.mission.runway.threshold_lat_deg,
            self.mission.runway.threshold_lon_deg,
            self.config.altitude_ft * 0.3048,
            # XPC POSI wire order is pitch, roll (the old permit names are reversed).
            2.0,
            0.0,
            true_heading,
            1.0,
        )
        await self.gateway.write_position(self.authority.issue_position_permit(position), position)
        heading = math.radians(true_heading)
        speed = self.config.airspeed_kt * 0.5144444444
        for name, value in (
            ("local_vx", speed * math.sin(heading)),
            ("local_vy", 0.0),
            ("local_vz", -speed * math.cos(heading)),
            ("P", 0.0),
            ("Q", 0.0),
            ("R", 0.0),
        ):
            await self.dref(f"sim/flightmodel/position/{name}", (value,))
        # Initialize instrument filter history only while physics is frozen, as in
        # the existing landing checkpoint setup. No state injection during measurement.
        for name, value in (
            ("sim/flightmodel/misc/h_ind", self.config.altitude_ft),
            ("sim/flightmodel/misc/h_ind2", self.config.altitude_ft),
            ("sim/flightmodel/position/vh_ind_fpm", 0.0),
            ("sim/flightmodel/position/vh_ind_fpm2", 0.0),
            ("sim/flightmodel/position/indicated_airspeed", self.config.airspeed_kt),
            ("sim/flightmodel/position/indicated_airspeed2", self.config.airspeed_kt),
        ):
            await self.dref(name, (value,))
        await self.pause(False)
        # Let avionics/engine filters converge at the frozen checkpoint before
        # admitting actual physics samples to the airborne envelope checks.
        await asyncio.sleep(3.0)
        await self.dref(PLANEPATH_OVERRIDE_DATAREF, planepath_override_values(False))
        # The pitot/static instruments also need time under normal physics after
        # a ground-to-air checkpoint, especially when the flight was just loaded.
        await asyncio.sleep(3.5)
        current = await self.adapter.read_snapshot()
        self.event("airborne_setup", snapshot=current.model_dump(mode="json"))
        return current

    async def write(self, output: ControlOutput) -> float:
        if not all(math.isfinite(v) for v in (output.pitch, output.roll, output.yaw)):
            raise RuntimeError("Non-finite control output")
        if abs(output.roll) > 0.4 or abs(output.pitch) > 0.45 or abs(output.yaw) > 0.5:
            raise RuntimeError("Control output outside experiment bounds")
        await self.gateway.write_controls(self.authority.issue_permit(output), output)
        self.writes += 1
        row = (await self.gateway.read_datarefs(("sim/joystick/yoke_roll_ratio",)))[0]
        if row:
            behavior.point("detail", "readback", readback_roll=row[0])
        if not row or abs(row[0] - output.roll) > 0.03:
            raise RuntimeError("Roll control readback mismatch")
        self.previous_command = output
        return row[0]

    async def run(self) -> dict[str, Any]:
        cfg = self.config
        with behavior.capture(
            self.directory, cfg.run_id, f"roll:{cfg.mode}", config=cfg,
            sample_hz=1.0 / cfg.sample_period_s,
            aircraft_package_hash=self.package.content_hash,
            pitch_configuration_hash=self.controller.hess.configuration_hash,
            roll_configuration_hash=(
                self.roll_channel.configuration_hash if self.roll_channel else None
            ),
        ):
            report = await self._run()
            behavior.annotation(run_status=report["status"], reason=report.get("error"))
            return report

    async def _run(self) -> dict[str, Any]:
        cfg = self.config
        report: dict[str, Any] = {
            "run_id": cfg.run_id,
            "status": "ABORTED",
            "config": cfg.model_dump(mode="json"),
        }
        (self.directory / "configuration.json").write_text(
            json.dumps(
                {
                    "experiment": cfg.model_dump(mode="json"),
                    "pitch_hash": self.controller.hess.configuration_hash,
                    "roll_manifest": self.roll_channel.manifest.model_dump(mode="json")
                    if self.roll_channel
                    else None,
                    "controller_hash": self.roll_channel.configuration_hash
                    if self.roll_channel
                    else None,
                    "aircraft_package_hash": self.package.content_hash,
                    "aircraft_file_sha256": sha256_file(get_settings().c172sp_acf_path),
                    "observation_datarefs": self.adapter.observation_datarefs,
                    "acceptance_criteria": ROLL_ACCEPTANCE,
                    "navigation_acceptance_criteria": NAVIGATION_ACCEPTANCE
                    if self.navigation
                    else None,
                    "roll_calibration": self.calibration.model_dump(mode="json")
                    if self.calibration
                    else None,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        behavior.phase("setup")
        try:
            snapshot = await self.setup()
            behavior.frame(snapshot)
            start = number(snapshot, "simulator.time_s")
            previous_time = start - cfg.sample_period_s
            wall_start = time.monotonic()
            previous_timing: dict[str, float] = {}
            while True:
                cycle_start = time.monotonic()
                now = number(snapshot, "simulator.time_s")
                elapsed = now - start
                dt = now - previous_time
                if elapsed >= cfg.settle_s + cfg.test_s:
                    break
                if (self.directory / "STOP").exists():
                    raise RuntimeError("Operator STOP requested")
                if time.monotonic() - wall_start > 2 * (cfg.settle_s + cfg.test_s) + 20:
                    raise RuntimeError("Experiment wall-clock deadline exceeded")
                if not 0 < dt <= 0.3:
                    self.event("sample_gap", dt_s=dt, previous_cycle=previous_timing)
                    raise RuntimeError(f"Experiment sample continuity lost: {dt}")
                verify_airborne(snapshot, cfg)
                if self.previous_command is not None:
                    for axis in ("pitch", "roll", "yaw"):
                        observed = number(snapshot, f"pilot_input.{axis}")
                        if abs(observed - getattr(self.previous_command, axis)) > 0.08:
                            raise RuntimeError(f"External control conflict: {axis}")
                testing = elapsed >= cfg.settle_s
                behavior.phase("measurement" if testing else "settle")
                t = max(0.0, elapsed - cfg.settle_s)
                self.controller.roll_channel = self.roll_channel if testing else None
                bank = (
                    cfg.bank_targets_deg[
                        min(int(t / cfg.bank_hold_s), len(cfg.bank_targets_deg) - 1)
                    ]
                    if testing
                    else 0.0
                )
                guidance = MissionGuidance(
                    phase=MissionPhaseState.CRUISE,
                    # Bank test permits heading to change; do not fight the turn with rudder.
                    target_heading_deg=number(snapshot, "navigation.heading_deg"),
                    target_airspeed_kt=cfg.airspeed_kt,
                    target_altitude_ft=cfg.altitude_ft,
                    target_pitch_deg=2.0,
                    target_roll_deg=bank if cfg.mode != "identify" else 0.0,
                    target_throttle=0.55,
                    source_rule_id="mission.cykf08.cruise",
                )
                intent = None
                navigation_trace = None
                if testing and self.navigation:
                    with behavior.span(
                        "cognition", "navigation.decision", source="navigation_scenario",
                        rule_id=guidance.source_rule_id, observed_sample_sequence=snapshot.sequence,
                    ) as decision:
                        intent, navigation_trace = self.navigation.step(snapshot, t)
                        behavior.annotation(decision=intent, navigation=navigation_trace)
                    if abs(navigation_trace.get("cross_track_m", 0)) > 150:
                        raise RuntimeError("Navigation cross-track exceeded 150 m")
                    decision_id = decision.identifier if decision else None
                else:
                    decision_id = behavior.point(
                        "cognition", "experiment.guidance", source="experiment_schedule",
                        rule_id=guidance.source_rule_id, observed_sample_sequence=snapshot.sequence,
                        decision=guidance, excitation_target_deg=bank,
                    )
                compute_start = time.monotonic()
                output = self.controller.compute(guidance, snapshot, dt, lateral_intent=intent)
                compute_s = time.monotonic() - compute_start
                if (
                    testing
                    and self.navigation
                    and abs(output.metadata["hess_roll"]["reference_deg"]) > 10
                ):
                    raise RuntimeError("Navigation reference exceeded verified +/-10 degree bank")
                if cfg.mode == "identify" and testing:
                    output = output.model_copy(update={"roll": excitation(t, cfg)})
                write_start = time.monotonic()
                with behavior.span(
                    "continuous", "control_cycle", origin="experiment",
                    decision_id=decision_id, aircraft_state=snapshot.signals,
                    target_heading_deg=guidance.target_heading_deg,
                    target_airspeed_kt=guidance.target_airspeed_kt,
                    target_altitude_ft=guidance.target_altitude_ft,
                    target_pitch_deg=guidance.target_pitch_deg, target_roll_deg=bank,
                    pitch=output.pitch, roll=output.roll, yaw=output.yaw, throttle=output.throttle,
                    controller=output.control_model_id,
                ):
                    readback = await self.write(output)
                write_s = time.monotonic() - write_start
                with self.control_path.open("a", encoding="utf-8") as stream:
                    stream.write(
                        json.dumps(
                            {
                                "elapsed_s": elapsed,
                                "test_time_s": t,
                                "testing": testing,
                                "sample_dt_s": dt,
                                "target_bank_deg": guidance.target_roll_deg,
                                "snapshot": snapshot.model_dump(mode="json"),
                                "output": output.model_dump(mode="json"),
                                "roll_readback": readback,
                                "compute_wall_s": compute_s,
                                "write_readback_wall_s": write_s,
                                "navigation": navigation_trace,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    stream.flush()
                if int(elapsed / 5) != int((elapsed - dt) / 5):
                    print(
                        json.dumps(
                            {
                                "elapsed_s": round(elapsed, 1),
                                "testing": testing,
                                "bank": number(snapshot, "attitude.roll_deg"),
                                "ias": number(snapshot, "airspeed.indicated_kt"),
                                "altitude": number(snapshot, "altitude.msl_ft"),
                                "navigation": navigation_trace,
                            }
                        ),
                        flush=True,
                    )
                previous_time = now
                await asyncio.sleep(
                    max(0.0, cfg.sample_period_s - (time.monotonic() - cycle_start))
                )
                read_start = time.monotonic()
                snapshot = await self.adapter.read_snapshot()
                behavior.frame(snapshot)
                previous_timing = {
                    "compute_s": compute_s,
                    "write_readback_s": write_s,
                    "read_s": time.monotonic() - read_start,
                    "total_cycle_s": time.monotonic() - cycle_start,
                }
            report["status"] = "COMPLETED_MEASUREMENTS"
        except Exception as exc:
            report["error"] = f"{type(exc).__name__}: {exc}"
            self.event("abort", error=report["error"])
        finally:
            behavior.phase(
                "cleanup",
                previous_status=(
                    "completed" if report["status"] == "COMPLETED_MEASUREMENTS" else "interrupted"
                ),
            )
            cleanup: list[str] = []
            if self.authority.state.value in {"ACTIVE", "ABORTING"}:
                try:
                    await self.pause(True, origin="safety_cleanup")
                    with behavior.span(
                        "continuous", "control_release", origin="safety_cleanup",
                        pitch=0, roll=0, yaw=0, throttle=0.55,
                    ):
                        await self.gateway.write_controls(
                            self.authority.issue_permit(
                                ControlOutput(
                                    control_model_id="roll_experiment_release",
                                    pitch=0,
                                    roll=0,
                                    yaw=0,
                                    throttle=0.55,
                                )
                            ),
                            ControlOutput(
                                control_model_id="roll_experiment_release",
                                pitch=0,
                                roll=0,
                                yaw=0,
                                throttle=0.55,
                            ),
                        )
                except Exception as exc:
                    cleanup.append(str(exc))
                    try:
                        await self.dref(
                            PLANEPATH_OVERRIDE_DATAREF, planepath_override_values(True),
                            origin="safety_cleanup",
                        )
                    except Exception as freeze_error:
                        cleanup.append(str(freeze_error))
                finally:
                    self.authority.release()
            report.update(
                control_writes=self.writes,
                cleanup_errors=cleanup,
                authority_state=self.authority.state.value,
            )
            if cleanup:
                report["status"] = "CLEANUP_REQUIRES_ATTENTION"
            self.event("finished", report=report)
            (self.directory / "report.json").write_text(
                json.dumps(report, indent=2), encoding="utf-8"
            )
        return report
