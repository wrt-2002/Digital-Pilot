from __future__ import annotations

from pathlib import Path

import pytest

from digital_pilot.settings import EnvironmentSettings


def test_settings_use_portable_defaults(tmp_path: Path) -> None:
    settings = EnvironmentSettings.load(project_root=tmp_path, environ={})
    assert settings.project_root == tmp_path.resolve()
    assert settings.xplane_root == (tmp_path / "external/X-Plane 11").resolve()
    assert settings.output_root == (tmp_path / "output/runs").resolve()
    assert settings.xpc_host == "127.0.0.1"
    assert settings.xpc_port == 49009
    assert settings.c172sp_acf_path.is_relative_to(settings.xplane_root)


def test_settings_environment_overrides_and_derived_paths(tmp_path: Path) -> None:
    xplane = tmp_path / "XP11"
    settings = EnvironmentSettings.load(
        project_root=tmp_path,
        environ={
            "XPLANE11_ROOT": str(xplane),
            "XPC_HOST": "192.0.2.10",
            "XPC_PORT": "49010",
        },
    )
    assert settings.xplane_root == xplane.resolve()
    assert settings.xpc_host == "192.0.2.10"
    assert settings.xpc_port == 49010
    assert (
        settings.xpc_plugin_path
        == (xplane / "Resources/plugins/XPlaneConnect/64/win.xpl").resolve()
    )


@pytest.mark.parametrize("port", ["0", "65536", "invalid"])
def test_settings_reject_invalid_ports(tmp_path: Path, port: str) -> None:
    with pytest.raises(ValueError, match="XPC_PORT"):
        EnvironmentSettings.load(project_root=tmp_path, environ={"XPC_PORT": port})
