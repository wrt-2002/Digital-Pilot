from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


def _path(value: str | None, fallback: Path) -> Path:
    return Path(value).expanduser().resolve() if value else fallback.resolve()


@dataclass(frozen=True, slots=True)
class EnvironmentSettings:
    project_root: Path
    output_root: Path
    xplane_root: Path
    xpc_host: str
    xpc_port: int
    c172sp_acf_path: Path
    xpc_plugin_path: Path
    xplane_navdata_path: Path
    reference_root: Path

    @classmethod
    def load(
        cls,
        *,
        project_root: Path | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> EnvironmentSettings:
        env = os.environ if environ is None else environ
        module_root = Path(__file__).resolve().parents[2]
        root = _path(env.get("DIGITAL_PILOT_ROOT"), project_root or module_root)
        xplane = _path(env.get("XPLANE11_ROOT"), root / "external" / "X-Plane 11")
        output = _path(env.get("DIGITAL_PILOT_OUTPUT_ROOT"), root / "output" / "runs")
        reference_root = _path(env.get("DIGITAL_PILOT_REFERENCE_ROOT"), root / "references")
        acf = _path(
            env.get("C172SP_ACF_PATH"),
            xplane / "Aircraft" / "Laminar Research" / "Cessna 172SP" / "Cessna_172SP.acf",
        )
        plugin = _path(
            env.get("XPC_PLUGIN_PATH"),
            xplane / "Resources" / "plugins" / "XPlaneConnect" / "64" / "win.xpl",
        )
        navdata = _path(
            env.get("XPLANE_NAVDATA_PATH"),
            xplane / "Custom Scenery" / "Global Airports" / "Earth nav data" / "apt.dat",
        )
        host = env.get("XPC_HOST", "127.0.0.1").strip()
        if not host:
            raise ValueError("XPC_HOST must not be empty")
        try:
            port = int(env.get("XPC_PORT", "49009"))
        except ValueError as exc:
            raise ValueError("XPC_PORT must be an integer") from exc
        if not 1 <= port <= 65535:
            raise ValueError("XPC_PORT must be within 1..65535")
        return cls(
            project_root=root,
            output_root=output,
            xplane_root=xplane,
            xpc_host=host,
            xpc_port=port,
            c172sp_acf_path=acf,
            xpc_plugin_path=plugin,
            xplane_navdata_path=navdata,
            reference_root=reference_root,
        )


def get_settings(project_root: Path | None = None) -> EnvironmentSettings:
    return EnvironmentSettings.load(project_root=project_root)
