"""Optional lateral channel for the existing pitch mission controller."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from pathlib import Path
from typing import Any

from digital_pilot.control.hess_roll import HessRollControlModel, RollOutputComposer
from digital_pilot.control.lateral_guidance import BankReference, LateralGuidance
from digital_pilot.control.lateral_state import number, on_ground
from digital_pilot.control.roll_config import (
    GeoPoint,
    HessRollManifest,
    LateralIntent,
    RollCalibration,
)
from digital_pilot.full_mission import FullMissionConfig, MissionGuidance
from digital_pilot.types import AircraftStateSnapshot, ControlOutput


class MissionRollChannel:
    def __init__(
        self, manifest: HessRollManifest, *, context_hash: str,
        calibration: RollCalibration | None = None, live_approved: bool = False,
        aircraft_id: str, aircraft_package_hash: str | None = None,
        aircraft_file_hash: str | None = None,
        mission_config: FullMissionConfig | None = None,
    ) -> None:
        self.manifest = manifest
        self.configuration_hash = hashlib.sha256(
            (context_hash + manifest.configuration_hash).encode()
        ).hexdigest()
        self.calibration = calibration
        self.live_approved = live_approved
        self.aircraft_id = aircraft_id
        self.package_hash = aircraft_package_hash
        self.aircraft_file_hash = aircraft_file_hash
        self.mission_config = mission_config
        if manifest.guidance.mode == "path_follow" and mission_config is None:
            raise ValueError("Path following requires the mission route")
        self.guide = LateralGuidance(manifest.guidance)
        self.hess = HessRollControlModel(manifest)
        self.composer = RollOutputComposer(manifest.execution)
        self.reset()
        if live_approved and not self.live_ready:
            raise ValueError("Roll live approval lacks matching calibration/evidence")

    @property
    def live_ready(self) -> bool:
        if self.manifest.execution.composition == "shadow":
            return True
        cal = self.calibration
        if not self.live_approved or cal is None:
            return False
        evidence = Path(cal.evidence_path)
        return bool(
            cal.aircraft_id == self.aircraft_id
            and cal.aircraft_package_hash == self.package_hash
            and cal.aircraft_file_sha256 == self.aircraft_file_hash
            and cal.controller_hash == self.configuration_hash
            and evidence.is_file()
            and hashlib.sha256(evidence.read_bytes()).hexdigest() == cal.evidence_sha256
        )

    def reset(self) -> None:
        self.guide.reset()
        self.hess.reset()
        self.composer.reset()
        self.reference: BankReference | None = None
        self.hess_output = 0.0
        self.trace: dict[str, Any] = {}
        self.active = False
        self.was_engaged = False

    def prepare(
        self, guidance: MissionGuidance, snapshot: AircraftStateSnapshot, dt_s: float,
        *, intent: LateralIntent | None = None,
    ) -> float | None:
        cfg = self.manifest
        enabled = guidance.phase.value in cfg.execution.enabled_phases
        enabled = enabled and not on_ground(snapshot)
        enabled = enabled and number(snapshot, "altitude.agl_ft") >= cfg.guidance.minimum_agl_ft
        if not enabled:
            if self.active:
                self.guide.reset()
                self.hess.reset()
            self.active = False
            self.reference = None
            self.trace = {"active": False, "reason": "phase_ground_or_agl"}
            return None
        tas = number(snapshot, "airspeed.true_kt")
        if tas < cfg.guidance.minimum_tas_kt:
            raise ValueError("True airspeed below roll operating range")
        if self.calibration is not None and not (
            self.calibration.minimum_tas_kt <= tas <= self.calibration.maximum_tas_kt
        ):
            raise ValueError("Roll calibration airspeed range exceeded")
        if intent is not None and intent.mode != cfg.guidance.mode:
            raise ValueError("Explicit lateral intent must match the calibrated guidance mode")
        intent = intent if intent is not None else self._intent(guidance)
        self.reference = self.guide.step(
            intent, snapshot, dt_s, approach=guidance.phase.value == "APPROACH"
        )
        self.hess_output, self.trace = self.hess.step(
            self.reference.reference_deg, snapshot, dt_s
        )
        self.active = True
        self.trace.update(active=True, guidance=asdict(self.reference),
                          requested_mode=cfg.guidance.mode,
                          route_waypoint_id=guidance.route_waypoint_id,
                          lateral_intent=intent.model_dump(mode="json"))
        # A shadow observation must leave legacy control exactly unchanged.
        return None if cfg.execution.composition == "shadow" else self.reference.reference_deg

    def _intent(self, guidance: MissionGuidance) -> LateralIntent:
        mode = self.manifest.guidance.mode
        if mode == "path_follow":
            # Takeoff/climb/cruise have no active route leg; use their explicit
            # magnetic heading until the existing mission state machine selects one.
            if guidance.route_waypoint_id is None:
                return LateralIntent(mode="heading_hold",
                                     heading_magnetic_deg=guidance.target_heading_deg)
            config = self.mission_config
            assert config is not None
            waypoints = config.route.waypoints
            index = next((i for i, point in enumerate(waypoints)
                          if point.waypoint_id == guidance.route_waypoint_id), None)
            if index is None:
                raise ValueError("Unknown lateral route waypoint")
            end = waypoints[index]
            if index:
                previous = waypoints[index - 1]
                start = GeoPoint(latitude_deg=previous.latitude_deg,
                                 longitude_deg=previous.longitude_deg)
            else:
                start = GeoPoint(latitude_deg=config.runway.threshold_lat_deg,
                                 longitude_deg=config.runway.threshold_lon_deg)
            return LateralIntent(mode=mode, leg_start=start, leg_end=GeoPoint(
                latitude_deg=end.latitude_deg, longitude_deg=end.longitude_deg,
            ))
        return LateralIntent(mode=mode, bank_deg=guidance.target_roll_deg,
                             heading_magnetic_deg=guidance.target_heading_deg)

    def finish(self, output: ControlOutput, dt_s: float) -> ControlOutput:
        composition = self.manifest.execution.composition
        trace = {**self.trace, "composition": composition,
                 "configuration_hash": self.configuration_hash,
                 "calibration_id": self.calibration.calibration_id if self.calibration else None,
                 "legacy_command": output.roll}
        roll = output.roll
        if self.active or self.was_engaged:
            roll, limits = self.composer.step(
                self.hess_output, output.roll, dt_s, active=self.active
            )
            trace.update(limits)
            self.was_engaged = composition in {"blend", "direct"}
            if not self.active and abs(roll - output.roll) < 1e-12:
                self.composer.reset()
                self.was_engaged = False
        ownership = dict(output.metadata.get("axis_ownership", {}))
        if self.active and composition != "shadow":
            ownership["roll"] = {
                "direct": "hess_roll", "blend": "legacy_hess_roll_blend",
                "legacy": "legacy_explicit_bank",
            }[composition]
        elif self.was_engaged:
            ownership["roll"] = "legacy_roll_transition"
        return output.model_copy(update={"roll": roll, "metadata": {
            **output.metadata, "hess_roll": trace, "axis_ownership": ownership,
            "pitch_controller_config_hash": output.metadata.get("controller_config_hash"),
            "controller_config_hash": self.configuration_hash,
        }})
