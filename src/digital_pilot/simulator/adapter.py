from __future__ import annotations

import hashlib
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from digital_pilot.simulator.xpc import StateGateway
from digital_pilot.types import AircraftStateSnapshot


class DataRefBinding(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    semantic_signal: str
    dataref: str
    unit: str
    writable: bool = False
    shape: Literal["scalar", "array"] = "scalar"
    expected_length: int = Field(default=1, ge=1, le=255)
    index: int = Field(default=0, ge=0)
    scale: float = 1.0
    offset: float = 0.0
    value_type: Literal["float", "bool", "ascii"] = "float"


class AircraftPackage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    package_id: str
    version: str
    content_hash: str
    root: Path
    manifest: dict[str, Any]
    identity: dict[str, Any]
    capabilities: dict[str, Any]
    datarefs: tuple[DataRefBinding, ...]
    commands: dict[str, Any]
    cockpit_layout: dict[str, Any]
    perceptual_objects: list[dict[str, Any]]
    instrument_semantics: dict[str, Any]
    motor_affordances: dict[str, Any]
    visual_scan_regions: dict[str, Any]
    units: dict[str, Any]
    limits: dict[str, Any]
    safety_envelope: dict[str, Any]
    control_parameters: dict[str, Any]

    @classmethod
    def load(cls, root: Path) -> AircraftPackage:
        filenames = {
            "manifest": "manifest.yaml",
            "identity": "identity.yaml",
            "capabilities": "capabilities.yaml",
            "datarefs": "datarefs.yaml",
            "commands": "commands.yaml",
            "cockpit_layout": "cockpit_layout.yaml",
            "perceptual_objects": "perceptual_objects.yaml",
            "instrument_semantics": "instrument_semantics.yaml",
            "motor_affordances": "motor_affordances.yaml",
            "visual_scan_regions": "visual_scan_regions.yaml",
            "units": "units.yaml",
            "limits": "limits.yaml",
            "safety_envelope": "safety_envelope.yaml",
            "control_parameters": "control_parameters.yaml",
        }
        loaded: dict[str, Any] = {}
        missing: list[str] = []
        for key, filename in filenames.items():
            path = root / filename
            if not path.exists():
                missing.append(filename)
                continue
            loaded[key] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if missing:
            raise ValueError(f"Incomplete aircraft package {root}: missing {missing}")
        for filename, content in loaded.items():
            if not isinstance(content, dict):
                raise ValueError(f"Expected mapping in {filename}.yaml")
            if content.get("schema_version") != "1.0":
                raise ValueError(
                    f"Unsupported schema_version in {filename}.yaml: "
                    f"{content.get('schema_version')!r}"
                )
        manifest = loaded["manifest"]
        package = cls(
            package_id=manifest["package_id"],
            version=str(manifest["version"]),
            content_hash=hashlib.sha256(
                "".join(
                    (root / filename).read_text(encoding="utf-8")
                    for filename in sorted(filenames.values())
                ).encode("utf-8")
            ).hexdigest(),
            root=root,
            manifest=manifest,
            identity=loaded["identity"],
            capabilities=loaded["capabilities"],
            datarefs=tuple(
                DataRefBinding.model_validate(item) for item in loaded["datarefs"]["bindings"]
            ),
            commands=loaded["commands"],
            cockpit_layout=loaded["cockpit_layout"],
            perceptual_objects=list(loaded["perceptual_objects"]["objects"]),
            instrument_semantics=loaded["instrument_semantics"],
            motor_affordances=loaded["motor_affordances"],
            visual_scan_regions=loaded["visual_scan_regions"],
            units=loaded["units"],
            limits=loaded["limits"],
            safety_envelope=loaded["safety_envelope"],
            control_parameters=loaded["control_parameters"],
        )
        package._validate_contract()
        return package

    def _validate_contract(self) -> None:
        semantic_ids: set[str] = set()
        physical_bindings: set[tuple[str, int]] = set()
        unit_map = {key: value for key, value in self.units.items() if key != "schema_version"}
        limits = self.limits.get("semantic_ranges", {})
        for binding in self.datarefs:
            if binding.semantic_signal in semantic_ids:
                raise ValueError(f"Duplicate semantic signal: {binding.semantic_signal}")
            semantic_ids.add(binding.semantic_signal)
            physical = (binding.dataref, binding.index)
            if physical in physical_bindings:
                raise ValueError(f"Duplicate DataRef/index binding: {physical}")
            physical_bindings.add(physical)
            if binding.writable:
                raise ValueError(f"Phase-1 DataRef must be read-only: {binding.semantic_signal}")
            if binding.index >= binding.expected_length:
                raise ValueError(
                    f"DataRef index exceeds expected_length: {binding.semantic_signal}"
                )
            configured_unit = unit_map.get(binding.semantic_signal)
            if configured_unit != binding.unit:
                raise ValueError(
                    f"DataRef unit mismatch for {binding.semantic_signal}: "
                    f"binding={binding.unit!r}, units={configured_unit!r}"
                )
            configured_range = limits.get(binding.semantic_signal)
            if configured_range is not None and (
                not isinstance(configured_range, list)
                or len(configured_range) != 2
                or configured_range[0] > configured_range[1]
            ):
                raise ValueError(f"Invalid semantic range for {binding.semantic_signal}")
        object_ids: set[str] = set()
        controls = self.motor_affordances.get("controls", {})
        for item in self.perceptual_objects:
            object_id = str(item.get("object_id", ""))
            if not object_id:
                raise ValueError("Perceptual object is missing object_id")
            if object_id in object_ids:
                raise ValueError(f"Duplicate perceptual object: {object_id}")
            object_ids.add(object_id)
            signal = item.get("semantic_signal")
            if signal and signal not in semantic_ids:
                raise ValueError(f"Unknown perceptual semantic signal: {signal}")
            control = item.get("semantic_control")
            if control and control not in controls:
                raise ValueError(f"Unknown perceptual semantic control: {control}")
        for control, affordance in controls.items():
            signal = affordance.get("verification_signal")
            if signal not in semantic_ids:
                raise ValueError(f"Unknown verification signal for {control}: {signal}")

    def with_state_extension(self, path: Path) -> AircraftPackage:
        """Opt in to extra read-only signals without changing the legacy package."""
        material = path.read_text(encoding="utf-8")
        extension = yaml.safe_load(material)
        if not isinstance(extension, dict) or extension.get("schema_version") != "1.0":
            raise ValueError("Invalid aircraft state extension")
        bindings = tuple(DataRefBinding.model_validate(row) for row in extension["bindings"])
        replacements = tuple(
            DataRefBinding.model_validate(row) for row in extension.get("binding_overrides", [])
        )
        existing = {row.semantic_signal: row for row in self.datarefs}
        replacement_map = {row.semantic_signal: row for row in replacements}
        if len(replacement_map) != len(replacements):
            raise ValueError("Duplicate aircraft binding override")
        for row in replacements:
            if (row.semantic_signal not in existing
                    or row.unit != existing[row.semantic_signal].unit):
                raise ValueError("Binding override must name an existing signal with the same unit")
        updated = self.model_copy(update={
            "datarefs": tuple(replacement_map.get(row.semantic_signal, row)
                              for row in self.datarefs) + bindings,
            "units": {**self.units, **{row.semantic_signal: row.unit for row in bindings}},
            "limits": {**self.limits, "semantic_ranges": {
                **self.limits.get("semantic_ranges", {}),
                **extension.get("semantic_ranges", {}),
            }},
            "capabilities": {**self.capabilities, "lateral_state": True},
            "content_hash": hashlib.sha256(
                (self.content_hash + material).encode("utf-8")
            ).hexdigest(),
        })
        if extension.get("expected_aircraft_icao"):
            updated.capabilities["expected_aircraft_icao"] = extension["expected_aircraft_icao"]
        updated._validate_contract()
        return updated


class AircraftAdapter:
    def __init__(
        self,
        package: AircraftPackage,
        gateway: StateGateway | None = None,
        *,
        observation_datarefs: dict[str, str] | None = None,
    ) -> None:
        self.package = package
        self.gateway = gateway
        self.observation_datarefs = dict(observation_datarefs or {})
        self.sequence = 0

    async def read_snapshot(self) -> AircraftStateSnapshot:
        if self.gateway is None:
            raise RuntimeError("No state gateway configured")
        bindings = self.package.datarefs
        rows = await self.gateway.read_datarefs(
            tuple(item.dataref for item in bindings) + tuple(self.observation_datarefs.values())
        )
        control_rows = rows[:len(bindings)] if self.observation_datarefs else rows
        if len(control_rows) != len(bindings):
            raise ValueError(f"Expected {len(bindings)} DataRef rows, received {len(control_rows)}")
        signals: dict[str, float | bool | str | list[float]] = {}
        stale_signals: set[str] = set()
        for binding, row in zip(bindings, control_rows, strict=True):
            if len(row) < binding.expected_length or binding.index >= len(row):
                raise ValueError(f"DataRef row too short for {binding.semantic_signal}")
            if binding.value_type == "ascii":
                if any(not math.isfinite(v) or not 0 <= v <= 127 or v != int(v) for v in row):
                    raise ValueError(f"Invalid ASCII DataRef: {binding.semantic_signal}")
                signals[binding.semantic_signal] = (
                    bytes(int(v) for v in row).split(b"\0")[0].decode()
                )
                continue
            raw = row[binding.index]
            if not math.isfinite(raw):
                raise ValueError(f"Non-finite DataRef value for {binding.semantic_signal}")
            value: float | bool = raw * binding.scale + binding.offset
            if binding.value_type == "bool":
                value = bool(round(value))
            signals[binding.semantic_signal] = value
            configured_range = self.package.limits.get("semantic_ranges", {}).get(
                binding.semantic_signal
            )
            if configured_range is not None and not (
                configured_range[0] <= float(value) <= configured_range[1]
            ):
                stale_signals.add(binding.semantic_signal)
        # Observations share the control snapshot timestamp but do not drive the controller.
        for name, row in zip(self.observation_datarefs, rows[len(bindings):], strict=False):
            if row and math.isfinite(row[0]):
                signals.setdefault(name, row[0])
        self.sequence += 1
        identity_token = self.package.package_id
        expected_icao = self.package.capabilities.get("expected_aircraft_icao")
        if expected_icao is not None:
            actual_icao = signals.get("aircraft.icao")
            if actual_icao != expected_icao:
                raise ValueError(f"Loaded aircraft ICAO mismatch: {actual_icao!r}")
            identity_token += f":{actual_icao}"
        return AircraftStateSnapshot(
            timestamp=datetime.now(UTC),
            sequence=self.sequence,
            request_sequence=self.sequence,
            simulator_time_s=self._optional_float(signals.get("simulator.time_s")),
            aircraft_id=self.package.package_id,
            aircraft_identity_token=identity_token,
            signals=signals,
            source="xpc",
            stale_signals=frozenset(stale_signals),
        )

    def fixture_snapshot(
        self, signals: dict[str, float | bool | str | list[float]]
    ) -> AircraftStateSnapshot:
        self.sequence += 1
        return AircraftStateSnapshot(
            sequence=self.sequence,
            request_sequence=self.sequence,
            simulator_time_s=self._optional_float(signals.get("simulator.time_s")),
            aircraft_id=self.package.package_id,
            aircraft_identity_token=self.package.package_id,
            signals=signals,
            source="fixture",
        )

    @staticmethod
    def _optional_float(value: float | bool | str | list[float] | None) -> float | None:
        if value is None:
            return None
        if isinstance(value, str | list):
            raise TypeError(f"Expected scalar simulator time, got {value!r}")
        return float(value)


class SimulatorSubsystem:
    """Read-only Phase-1 simulator composition root."""

    def __init__(self, adapter: AircraftAdapter) -> None:
        self.adapter = adapter

    async def snapshot(self) -> AircraftStateSnapshot:
        return await self.adapter.read_snapshot()
