"""Fit and evaluate offline CYKF 26 longitudinal HITL recordings."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Literal

from digital_pilot.ast_presim import AXES
from digital_pilot.control.perceptual_gate import SPMContract
from digital_pilot.hitl_protocol import (
    MODELS,
    SCENARIOS,
    HitlTrialRecord,
    HumanModelConsistency,
    IdentifiedPilotParameters,
    LongitudinalEvolution,
    SyntheticSession,
    build_synthetic_session,
    evaluate_human_model_consistency,
    identify_participant_parameters,
    load_hitl_trials,
    summarize_longitudinal_evolution,
)

ROOT = Path(__file__).resolve().parents[1]
SEED = 127


class EvaluationReport(SPMContract):
    data_mode: Literal["synthetic_demo", "recorded_hitl"]
    replay_seed: int
    fits: tuple[IdentifiedPilotParameters, ...]
    heldout: tuple[HumanModelConsistency, ...]
    longitudinal: tuple[LongitudinalEvolution, ...]


def _measure(
    trials: tuple[HitlTrialRecord, ...],
    *,
    synthetic: bool,
) -> EvaluationReport:
    groups: dict[tuple[str, str], list[HitlTrialRecord]] = {}
    fit_records = []
    results = []
    for trial in trials:
        subject = (trial.hardware.participant_code, trial.hardware.session_stage)
        groups.setdefault(subject, []).append(trial)
    for subject, group in sorted(groups.items()):
        train = [trial for trial in group if trial.split_role == "identification_train"]
        heldout = [trial for trial in group if trial.split_role == "out_of_sample_test"]
        try:
            fit = identify_participant_parameters(train, root=ROOT)
        except ValueError as error:
            raise ValueError(f"{subject[0]} / {subject[1]}: {error}") from None
        fit_records.append(fit)
        for trial in heldout:
            try:
                result = evaluate_human_model_consistency(ROOT, trial, fit, seed=SEED)
            except ValueError as error:
                raise ValueError(f"Trial {trial.trial_id}: {error}") from None
            results.append(result)
    if not results:
        raise ValueError("The input provides no out-of-sample benchmark flights")
    return EvaluationReport(
        data_mode="synthetic_demo" if synthetic else "recorded_hitl",
        replay_seed=SEED,
        fits=tuple(fit_records),
        heldout=tuple(results),
        longitudinal=summarize_longitudinal_evolution(fit_records, results),
    )


def _number(value: float | None, fmt: str = ".4f") -> str:
    return "—" if value is None else format(value, fmt)


def _table(report: EvaluationReport, synthetic: tuple[SyntheticSession, ...]) -> str:
    lines = [
        "# CYKF 26 longitudinal HITL evaluation",
        "",
        "Synthetic fixture data from the offline C172 surrogate."
        if synthetic
        else "Read-only replay of recorded HITL data and separate offline plant simulations.",
        "",
        "Calibration uses exogenous pitch, bank and heading targets in the linear tracking "
        "maneuver. Gaze estimates use training trials only. Held-out predictions use the "
        "recorded trajectory and the frozen fit. Closed-loop trajectory metrics use the "
        "offline plant over the observed time horizon and are available in the JSON report.",
        "",
        "## Parameter recovery",
        "",
        "| Participant | Session | Delay (s) | Pitch gain | Roll gain | Yaw gain "
        "| Internal model fidelity | Remnant RMS (N) | Mean scan period (s) | Fit RMSE |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    truth_by_session = {
        (
            session.trials[0].hardware.participant_code,
            session.trials[0].hardware.session_stage,
        ): session.truth
        for session in synthetic
    }
    for fit in report.fits:
        observed_scans = [
            estimate.median_s
            for estimate in fit.scan_intervals.values()
            if not estimate.used_fallback
        ]
        mean_scan = sum(observed_scans) / len(observed_scans) if observed_scans else None
        truth = truth_by_session.get((fit.participant_code, fit.session_stage))
        values = [
            f"{getattr(fit, key):.4f}" + (f" / {getattr(truth, key):.4f}" if truth else "")
            for key in ("tau0_s", "ke_pitch", "ke_roll", "ke_yaw", "alpha_m", "sigma_remnant")
        ]
        lines.append(
            f"| {fit.participant_code} | {fit.session_stage} | {' | '.join(values)} "
            f"| {_number(mean_scan)} | {fit.fit_rmse:.6f} |"
        )
    if synthetic:
        lines.extend(("", "Parameter pairs are estimate / synthetic truth."))
    lines.extend(
        (
            "",
            "## Held-out AST 2A input prediction",
            "",
            "MAE and RMSE use normalized inceptor ratios. Dwell Wasserstein distances use seconds "
            "and Phase 3 velocity thresholds. A zero-duration atom represents absent dwells.",
            "",
            "| Participant | Session | Rep | Model | Pitch MAE | Roll MAE | Yaw MAE | Throttle MAE "
            "| Mean MAE | Mean RMSE | Mean dwell W1 (s) | "
            "Throttle events Δ | HR ρ | Respiration ρ |",
            "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: "
            "| ---: | ---: | ---: | ---: | ---: | ---: |",
        )
    )
    for trial in report.heldout:
        if trial.scenario_id != SCENARIOS[2]:
            continue
        for name in MODELS:
            row = trial.models[name]
            axes = " | ".join(f"{row.axis_metrics[axis].mae:.5f}" for axis in AXES)
            lines.append(
                f"| {trial.participant_code} | {trial.session_stage} | {trial.repetition} "
                f"| {name} | {axes} | {row.mean_axis_mae:.5f} | {row.mean_axis_rmse:.5f} "
                f"| {row.mean_dwell_wasserstein_s:.4f} | {row.throttle_step_difference:+d} "
                f"| {_number(row.heart_rate_urgency_rho)} "
                f"| {_number(row.respiration_urgency_rho)} |"
            )
    lines.extend(
        (
            "",
            "## Within-participant change",
            "",
            "Changes are trained minus novice. Held-out MAE uses matched scenario, "
            "weather severity and repetition across sessions.",
            "",
            "| Participant | Delay Δ (s) | Fidelity Δ | Scan period Δ (s) "
            "| Held-out MAE Δ | Matched |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        )
    )
    for row in report.longitudinal:
        lines.append(
            f"| {row.participant_code} | {row.delta_tau0_s:+.4f} | {row.delta_alpha_m:+.4f} "
            f"| {_number(row.delta_mean_scan_s, '+.4f')} "
            f"| {_number(row.delta_heldout_mae, '+.5f')} | {row.matched_heldout_conditions} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "Calibration snapshots need exogenous hitl.reference_pitch_deg, "
            "hitl.reference_roll_deg and hitl.reference_yaw_deg signals."
        ),
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--synthetic-demo", action="store_true")
    source.add_argument("--input-dir", type=Path, help="Directory of JSON records/arrays or JSONL")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    sessions: tuple[SyntheticSession, ...] = ()
    try:
        if args.synthetic_demo:
            sessions = tuple(
                build_synthetic_session(ROOT, stage, seed=SEED, participant_index=index)
                for index in range(2)
                for stage in ("session1_novice", "session2_trained")
            )
            trials = tuple(trial for session in sessions for trial in session.trials)
        else:
            trials = load_hitl_trials(args.input_dir)
        report = _measure(trials, synthetic=bool(sessions))
    except ValueError as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    directory: Path = args.output_dir
    directory.mkdir(parents=True, exist_ok=True)
    payload = report.model_dump(mode="json")
    if sessions:
        payload["synthetic_sessions"] = [
            {
                "participant_code": session.trials[0].hardware.participant_code,
                "session_stage": session.trials[0].hardware.session_stage,
                "truth": session.truth.model_dump(mode="json"),
                "session_plan": [trial.model_dump(mode="json") for trial in session.session_plan],
            }
            for session in sessions
        ]
    (directory / "hitl_evaluation_summary.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (directory / "hitl_evaluation_table.md").write_text(_table(report, sessions), encoding="utf-8")


if __name__ == "__main__":
    main()
