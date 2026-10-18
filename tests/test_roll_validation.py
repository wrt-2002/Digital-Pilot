import math

import pytest
from test_hess_roll import manifest

from digital_pilot.control.roll_validation import identify_roll_response, run_offline_roll_case


def identification_rows(sign: int = 1):
    rate = 0.0
    rows = []
    for i in range(300):
        command = .1 * math.sin(i * .13)
        rows.append({"time_s": i * .1, "roll_rate_deg_s": rate, "roll_input": command})
        rate += (-2 * rate + sign * 30 * command + .05) * .1
    return rows


@pytest.mark.parametrize("sign", [1, -1])
def test_identification_recovers_direction_damping_and_gain(sign: int) -> None:
    fit = identify_roll_response(identification_rows(sign))
    assert fit["a_per_s"] == pytest.approx(-2)
    assert fit["b_deg_s2_per_ratio"] == pytest.approx(sign * 30)
    assert fit["input_sign"] == sign
    assert fit["validation_r_squared"] == pytest.approx(1)


def test_identification_rejects_unexcited_or_discontinuous_data() -> None:
    rows = identification_rows()
    rows[20]["time_s"] += 1
    with pytest.raises(ValueError, match="continuous"):
        identify_roll_response(rows)
    rows = identification_rows()
    for row in rows:
        row["roll_input"] = 0
    with pytest.raises(ValueError, match="excited"):
        identify_roll_response(rows)


@pytest.mark.parametrize("speed,dt", [(70, .1), (90, .05), (90, .1), (110, .2)])
def test_synthetic_roll_doublets_are_stable(speed: float, dt: float) -> None:
    result = run_offline_roll_case(manifest(composition="direct"),
                                   speed_kt=speed, sample_period_s=dt)
    assert result["passed"], {k: v for k, v in result.items() if k != "samples"}
    assert result["network_write_packets"] == 0
    assert all(abs(r["command"]) <= .4 for r in result["samples"])
