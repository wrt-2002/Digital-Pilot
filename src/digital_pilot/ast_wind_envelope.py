"""Seed-paired wind stress tests for the offline C172 benchmark."""

from collections import Counter
from pathlib import Path
from statistics import fmean

from pydantic import Field

from digital_pilot.ast_presim import FIDELITY, AstBenchmarkScenario, ModelId, run_trial
from digital_pilot.control.perceptual_gate import SPMContract


class WindCell(SPMContract):
    condition: str
    model: ModelId
    crosswind_kt: float
    gust_kt: float
    seeds: tuple[int, ...]
    outcomes: dict[str, int]
    success_rate: float = Field(ge=0, le=1)
    max_abs_cross_track_m: float = Field(ge=0)
    go_around_rate: float = Field(ge=0, le=1)
    touchdown_count: int = Field(ge=0)
    mean_touchdown_sink_fpm: float | None
    simulation_fidelity: str = FIDELITY


def evaluate_wind_cell(
    root: Path,
    scenario: AstBenchmarkScenario,
    model: ModelId,
    crosswind_kt: float,
    gust_kt: float,
    seeds: tuple[int, ...],
) -> WindCell:
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("Provide distinct paired seeds")
    params = scenario.model_dump()
    params["wind"].update(
        speed_kt=crosswind_kt,
        gust_kt=gust_kt,
        direction_relative_deg=90 if scenario.is_takeoff else -90,
    )
    trial_scenario = AstBenchmarkScenario.model_validate(params)
    rows = [run_trial(root, trial_scenario, model, seed=seed).metrics for seed in seeds]
    sinks = [r.touchdown_sink_fpm for r in rows if r.touchdown_sink_fpm is not None]
    return WindCell(
        condition=scenario.condition.split("/")[0],
        model=model,
        seeds=seeds,
        crosswind_kt=crosswind_kt,
        gust_kt=gust_kt,
        outcomes=dict(Counter(r.outcome for r in rows)),
        success_rate=fmean(
            r.outcome in ("landed", "climb_complete", "go_around_complete") for r in rows
        ),
        max_abs_cross_track_m=max(r.max_abs_cross_track_m for r in rows),
        go_around_rate=fmean(r.go_around_triggered for r in rows),
        touchdown_count=len(sinks),
        mean_touchdown_sink_fpm=fmean(sinks) if sinks else None,
    )
