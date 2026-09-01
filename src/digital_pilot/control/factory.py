from __future__ import annotations

from typing import Literal

from digital_pilot.control.hess import HessControlModel, ShadowCompareControlModel
from digital_pilot.control.hess_config import HessParameters, HessPitchMapping
from digital_pilot.control.models import ControlModel

ControlSelection = Literal["legacy", "hess", "shadow_compare"]


def build_control_model(
    *,
    legacy: ControlModel,
    selection: ControlSelection = "legacy",
    hess_parameters: HessParameters | None = None,
    hess_mapping: HessPitchMapping | None = None,
) -> ControlModel:
    if selection == "legacy":
        return legacy
    if hess_parameters is None or hess_mapping is None:
        raise ValueError("Hess selection requires parameters and pitch mapping")
    hess = HessControlModel(hess_parameters, hess_mapping, legacy)
    if selection == "hess":
        return hess
    if selection == "shadow_compare":
        return ShadowCompareControlModel(legacy, hess)
    raise ValueError(f"Unsupported control selection: {selection}")
