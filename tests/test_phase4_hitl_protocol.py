from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from digital_pilot.hitl_protocol import (
    LEAKAGE_ERROR,
    GazeFixationSample,
    HitlFlightFrame,
    HitlHardwareMetadata,
    HitlTrialRecord,
    build_counterbalanced_session_plan,
    build_synthetic_session,
    evaluate_human_model_consistency,
    extract_empirical_scan_intervals,
    identify_participant_parameters,
    load_hitl_trials,
    spearman_rank_correlation,
    summarize_longitudinal_evolution,
)

ROOT = Path(__file__).resolve().parents[1]


def test_balanced_plan_roles_and_determinism() -> None:
    def design(index: int):
        return build_counterbalanced_session_plan(index, "session1_novice", seed=71, repetitions=2)

    rows = [design(index) for index in range(4)]
    assert rows[0] == design(0)
    assert all(row[0].scenario_id == "CALIB_STEP_MULTISINE" for row in rows)
    assert all(len({row[column].scenario_id for row in rows}) == 4 for column in range(1, 9))
    pairs = Counter(
        (before.scenario_id, after.scenario_id)
        for row in rows
        for before, after in zip(row[1:4], row[2:5], strict=True)
    )
    assert len(pairs) == 12 and set(pairs.values()) == {1}
    for row in rows:
        assert {
            (trial.scenario_id, trial.repetition)
            for trial in row
            if trial.split_role == "identification_train"
        } == {("CALIB_STEP_MULTISINE", 1), ("AST_1A_CALM_TAKEOFF", 1)}
    with pytest.raises(ValueError):
        design(True)


def test_gaze_revisits_merge_fixation_updates_and_ignore_blinks() -> None:
    aoi = "attitude_indicator"
    gaze = (
        GazeFixationSample(monotonic_time_s=0, aoi=aoi, dwell_duration_s=0.2, confidence=1),
        GazeFixationSample(monotonic_time_s=0.1, aoi=aoi, confidence=1),
        GazeFixationSample(monotonic_time_s=0.3, aoi="blink_lost", confidence=1),
        GazeFixationSample(monotonic_time_s=0.4, aoi="other", confidence=1),
        GazeFixationSample(monotonic_time_s=0.7, aoi=aoi, confidence=0.1),
        GazeFixationSample(monotonic_time_s=1, aoi=aoi, confidence=1),
        GazeFixationSample(monotonic_time_s=1.3, aoi="heading_indicator", confidence=1),
        GazeFixationSample(monotonic_time_s=3, aoi=aoi, confidence=1),
    )
    intervals = extract_empirical_scan_intervals(gaze, fallback_interval_s=0.4)
    assert intervals["pitch"].median_s == intervals["roll"].median_s == 1.5
    assert intervals["pitch"].iqr_s == 0.5
    assert intervals["yaw"].used_fallback and intervals["yaw"].median_s == 0.4
    assert intervals["airspeed"].used_fallback and intervals["airspeed"].iqr_s is None


def test_spearman_missing_ties_and_constant() -> None:
    assert spearman_rank_correlation([1, 2, 3, 4], [8, None, 5, 1]) == pytest.approx(-1)
    assert spearman_rank_correlation([1, 1, 4], [3, 3, 9]) == pytest.approx(1)
    assert spearman_rank_correlation([0, 0, 0], [1, 2, 4]) is None
    assert spearman_rank_correlation([], []) is None
    with pytest.raises(ValueError):
        spearman_rank_correlation([1, 2, 3], [True, 2, 3])


@pytest.fixture(scope="module")
def synthetic_sessions():
    return tuple(
        build_synthetic_session(ROOT, stage, seed=127)
        for stage in ("session1_novice", "session2_trained")
    )


def test_strict_contract_and_train_leakage(synthetic_sessions) -> None:
    novice = synthetic_sessions[0]
    test = next(trial for trial in novice.trials if trial.split_role == "out_of_sample_test")
    with pytest.raises(ValueError) as error:
        identify_participant_parameters([test])
    assert str(error.value) == LEAKAGE_ERROR
    with pytest.raises(ValueError) as error:
        identify_participant_parameters(
            [test.model_copy(update={"split_role": "identification_train"})]
        )
    assert str(error.value) == LEAKAGE_ERROR
    frame = test.flight_frames[0]
    for update in (
        {"human_throttle": True},
        {"human_throttle": np.bool_(True)},
        {"human_yaw": np.inf},
        {"monotonic_time_s": np.nan},
    ):
        with pytest.raises(ValidationError):
            HitlFlightFrame.model_validate({**frame.model_dump(), **update})
    for update in (
        {"participant_code": "student@example.test"},
        {"name": "A"},
        {"axis_deadzones": {"pitch": False}},
    ):
        with pytest.raises(ValidationError):
            HitlHardwareMetadata.model_validate({**test.hardware.model_dump(), **update})
    with pytest.raises(ValidationError):
        HitlTrialRecord.model_validate({**test.model_dump(), "flight_frames": (frame, frame)})


def test_parameter_recovery_shadow_and_longitudinal(synthetic_sessions) -> None:
    fits = []
    predictions = []
    for session in synthetic_sessions:
        train = [trial for trial in session.trials if trial.split_role == "identification_train"]
        fit = identify_participant_parameters(train)
        fits.append(fit)
        assert fit.tau0_s == pytest.approx(session.truth.tau0_s, abs=0.021)
        assert fit.alpha_m == pytest.approx(session.truth.alpha_m, abs=0.15)
        assert fit.ke_pitch == pytest.approx(session.truth.ke_pitch, rel=0.05)
        assert fit.ke_roll == pytest.approx(session.truth.ke_roll, rel=0.05)
        assert fit.ke_yaw == pytest.approx(session.truth.ke_yaw, rel=0.05)
        assert fit.sigma_remnant == pytest.approx(session.truth.sigma_remnant, rel=0.30)
        trial = next(
            t for t in session.trials if t.scenario_id == "AST_2A_HIGH_ENERGY_OFFSET_APPROACH"
        )
        result = evaluate_human_model_consistency(ROOT, trial, fit)
        predictions.append(result)
        dm = result.models["DM-4Axis-SPM"]
        assert dm.closed_loop_fidelity == "offline_coupled_6dof_presim"
        assert dm.closed_loop_trajectory_agreement is not None
        assert dm.closed_loop_trajectory_agreement.compared_duration_s > 0
        reused = train[1].model_copy(
            update={
                "trial_id": "relabeled-training-capture",
                "repetition": 2,
                "split_role": "out_of_sample_test",
            }
        )
        with pytest.raises(ValueError, match="duplicates a training record"):
            evaluate_human_model_consistency(ROOT, reused, fit)
        assert len(dm.urgency) == len(trial.flight_frames)
        assert dm.heart_rate_urgency_rho is not None
        assert dm.respiration_urgency_rho is None
        for model in ("M0_PID", "M1_Vanilla_Hess"):
            assert dm.mean_axis_mae < result.models[model].mean_axis_mae
            assert dm.mean_dwell_wasserstein_s < result.models[model].mean_dwell_wasserstein_s
        with pytest.raises(ValueError):
            evaluate_human_model_consistency(ROOT, train[0], fit)
    novice, trained = fits
    assert trained.tau0_s < novice.tau0_s
    assert trained.alpha_m > novice.alpha_m
    (pair,) = summarize_longitudinal_evolution(fits, predictions)
    assert pair.delta_tau0_s < 0 and pair.delta_alpha_m > 0 and pair.delta_mean_scan_s < 0
    assert pair.delta_heldout_mae < 0


def test_record_load_json_and_jsonl(tmp_path: Path, synthetic_sessions) -> None:
    first, second = synthetic_sessions[0].trials[:2]
    (tmp_path / "calibration.json").write_text(first.model_dump_json(), encoding="utf-8")
    (tmp_path / "flights.jsonl").write_text(
        "\n" + second.model_dump_json() + "\n", encoding="utf-8"
    )
    assert load_hitl_trials(tmp_path) == (first, second)


def test_no_live_gateway_imports() -> None:
    for relative in ("src/digital_pilot/hitl_protocol.py", "scripts/evaluate_hitl_similarity.py"):
        path = ROOT / relative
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
