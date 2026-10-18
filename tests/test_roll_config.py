import pytest
from pydantic import ValidationError

from digital_pilot.control.roll_config import (
    HessRollMapping,
    LateralGuidanceConfig,
    LateralIntent,
    RollExecutionConfig,
)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1, 0, 30])
def test_bank_limit_rejects_invalid_and_envelope_boundary(value: float) -> None:
    with pytest.raises(ValidationError):
        LateralGuidanceConfig(bank_limit_deg=value)


def test_modes_require_explicit_targets_and_complete_mapping() -> None:
    for mode in ("bank_hold", "heading_hold", "path_follow"):
        with pytest.raises(ValidationError):
            LateralIntent(mode=mode)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        HessRollMapping(gain_ratio_per_n=0.1)
    with pytest.raises(ValidationError):
        RollExecutionConfig(enabled_phases=("TAKEOFF_ROLL",))
    assert not HessRollMapping().calibrated
    assert HessRollMapping(gain_ratio_per_n=0.1, sign=1).calibrated


def test_hash_covers_guidance_and_output_configuration() -> None:
    assert LateralGuidanceConfig().configuration_hash != LateralGuidanceConfig(
        heading_gain_per_s=0.2
    ).configuration_hash
    assert RollExecutionConfig().configuration_hash != RollExecutionConfig(
        composition="direct"
    ).configuration_hash
