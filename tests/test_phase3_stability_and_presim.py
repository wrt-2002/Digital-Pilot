from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from digital_pilot.ast_presim import (
    FIDELITY,
    AstBenchmarkScenario,
    CoupledC172PreSimPlant,
    load_benchmark_scenarios,
    run_trial,
    wasserstein_1d,
)
from digital_pilot.control.stability_analysis import (
    StabilityCase,
    analyze_stability,
    deadband_describing_function,
    empirical_describing_function,
    load_stability_cases,
    pilot_frequency_response,
    scan_hold_response,
)

ROOT = Path(__file__).resolve().parents[1]


def test_sidf_and_scan_hold() -> None:
    assert deadband_describing_function(0.1, 0.2) == 0
    assert deadband_describing_function(0.2, 0.2) == 0
    gains = [deadband_describing_function(a, 0.2) for a in (0.3, 1, 10, 1000)]
    assert 0 < gains[0] < gains[1] < gains[2] < gains[3] < 1
    omega = np.array([0.0, 1.5, 3.0])
    np.testing.assert_array_equal(scan_hold_response(omega, 0), 1)
    response = scan_hold_response(omega, 0.2)
    assert response[0] == 1
    np.testing.assert_allclose(response[1:], (1 - np.exp(-0.2j * omega[1:])) / (0.2j * omega[1:]))
    with pytest.raises(ValueError):
        deadband_describing_function(True, 0.2)
    with pytest.raises(ValueError):
        scan_hold_response(np.array([True]), 0.2)


def test_stability_sensitivities_and_proficiency() -> None:
    cases = load_stability_cases(ROOT)
    skilled, novice = cases["pitch"]
    margins = [
        analyze_stability(skilled.model_copy(update={"scan_interval_s": interval})).phase_margin_deg
        for interval in (0.1, 0.25, 0.6)
    ]
    assert all(margin is not None for margin in margins)
    assert margins[0] > margins[1] > margins[2]
    delayed = skilled.model_copy(
        update={"parameters": skilled.parameters.model_copy(update={"tau0_s": 0.25})}
    )
    nominal, slower, stressed = map(analyze_stability, (skilled, delayed, novice))
    assert nominal.phase_margin_deg > slower.phase_margin_deg
    assert nominal.phase_margin_deg > stressed.phase_margin_deg
    assert nominal.closed_loop_peak_resonance_db < stressed.closed_loop_peak_resonance_db


def test_empirical_gate_and_hess_fundamental() -> None:
    skilled = load_stability_cases(ROOT)["roll"][0]
    case = StabilityCase.model_validate(
        {
            **skilled.model_dump(),
            "scan_interval_s": 0.2,
            "extrapolation_weight": 0.6,
            "urgency": 0.0,
        }
    )
    omega = 2 * np.pi / 4
    analytical = pilot_frequency_response(case, np.array([omega]))[0]
    measured = empirical_describing_function(case, omega, dt_s=0.004)
    assert measured == pytest.approx(analytical, rel=0.035)


def test_scenarios_and_strict_fields() -> None:
    scenarios = load_benchmark_scenarios(ROOT)
    assert [row.condition for row in scenarios] == [
        "1A",
        "1B",
        "2A",
        "2B/recoverable",
        "2B/go_around_boundary",
    ]
    assert {row.runway_id for row in scenarios} == {"26"}
    assert scenarios[2].initial_cross_m == -120
    assert scenarios[2].initial_glide_offset_ft == 120
    assert scenarios[3].wind.direction_relative_deg == -90
    assert scenarios[4].active_wind.gust_kt == 6
    for update in (
        {"wind": {"speed_kt": True, "direction_relative_deg": 0, "gust_kt": 0}},
        {"initial_ias_kt": float("nan")},
        {"duration_s": float("inf")},
        {"runway_id": "08"},
        {"extra": 0},
    ):
        with pytest.raises(ValidationError):
            AstBenchmarkScenario.model_validate({**scenarios[0].model_dump(), **update})


def test_wasserstein_exact_unequal_sample_counts() -> None:
    u = np.array([0, 2])
    v = np.array([1, 2, 3])
    assert wasserstein_1d(u, u) == 0
    assert wasserstein_1d(u, v) == pytest.approx(1)
    assert wasserstein_1d(u + 13, v + 13) == wasserstein_1d(v, u)
    assert wasserstein_1d(u, u + 13) == 13
    with pytest.raises(ValueError):
        wasserstein_1d([], v)


@pytest.mark.parametrize("dt_s", [0.02, 0.10])
def test_plant_snapshot_fidelity_and_reproducibility(dt_s: float) -> None:
    scenario = load_benchmark_scenarios(ROOT)[1]
    first = CoupledC172PreSimPlant(scenario, seed=10, dt_s=dt_s).snapshot()
    second = CoupledC172PreSimPlant(scenario, seed=10, dt_s=dt_s).snapshot()
    assert first == second
    assert first.signals["simulation_fidelity"] == FIDELITY
    assert first.source == "fixture"


@pytest.mark.parametrize("index", [0, 1])
def test_skilled_takeoff_and_climb(index: int) -> None:
    scenario = load_benchmark_scenarios(ROOT)[index]
    result = run_trial(ROOT, scenario, "M3_DM_4Axis_Skilled", seed=10)
    assert result.metrics.max_abs_cross_track_m < 12
    assert result.metrics.final_agl_ft >= 150
    assert result.metrics.final_vertical_speed_fpm > 0
    assert result.metrics.outcome == "climb_complete"


def test_recovery_and_go_around() -> None:
    scenarios = load_benchmark_scenarios(ROOT)
    recovery = run_trial(ROOT, scenarios[2], "M3_DM_4Axis_Skilled", seed=10)
    baseline = run_trial(ROOT, scenarios[2], "M0_PID", seed=10)
    assert "ENERGY_RECOVERY_INTERCEPT" in recovery.metrics.tactical_modes
    assert 1 <= recovery.metrics.throttle_discrete_step_count <= 15
    assert recovery.metrics.throttle_discrete_step_count * 5 < (
        baseline.metrics.throttle_discrete_step_count
    )
    assert recovery.metrics.outcome == "approach_reacquired"
    landing = run_trial(ROOT, scenarios[3], "M3_DM_4Axis_Skilled", seed=10)
    assert landing.metrics.outcome == "landed"
    go_around = run_trial(ROOT, scenarios[4], "M3_DM_4Axis_Skilled", seed=10)
    assert "PROACTIVE_GO_AROUND" in go_around.metrics.tactical_modes
    trigger_agl = go_around.metrics.go_around_trigger_agl_ft
    assert trigger_agl is not None and trigger_agl > 100
    assert go_around.metrics.final_agl_ft >= trigger_agl + 150
    assert go_around.metrics.touchdown_along_m is None
    assert go_around.metrics.outcome == "go_around_complete"


def test_fifty_hertz_approach_and_touchdown() -> None:
    scenario = load_benchmark_scenarios(ROOT)[3]
    result = run_trial(ROOT, scenario, "M3_DM_4Axis_Skilled", seed=10, dt_s=0.02)
    assert result.metrics.outcome == "landed"
    assert result.metrics.touchdown_sink_fpm is not None
    assert result.metrics.touchdown_sink_fpm < 400
    assert result.terminal_state.on_ground


def test_offline_modules_have_no_live_imports() -> None:
    for filename in ("ast_presim.py", "control/stability_analysis.py"):
        path = ROOT / "src/digital_pilot" / filename
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [alias.name for alias in node.names]
                if isinstance(node, ast.ImportFrom):
                    names.append(node.module or "")
                assert not any(
                    forbidden in name
                    for name in names
                    for forbidden in ("xpc", "socket", "ast_live", "ast_approach", "flight_control")
                )
