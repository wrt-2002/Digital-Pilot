from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from digital_pilot.control.hess_config import HessModelManifest, HessParameters
from digital_pilot.control.hess_core import (
    HessPilotCore,
    NeuromuscularModel,
    PilotInternalModel,
    PilotRemnantModel,
    SampleDelay,
    SigmaStrategy,
)


def _parameters(**updates: object) -> HessParameters:
    values: dict[str, object] = {
        "controller_version": "1.0.0",
        "profile_id": "test-profile",
        "profile_version": "1.0.0",
        "skill_level": 0.5,
        "tau0_s": 0.03,
        "tau1_s": 0.02,
        "ke": 1.0,
        "kedot": 1.0,
        "sigma_mode": "hard_switch",
        "sigma_threshold": 0.0,
        "sigma_beta": 80.0,
        "k1": 0.12,
        "t1_s": 0.10,
        "k2_true": 0.20,
        "t2_true_s": 0.35,
        "alpha_m": 1.0,
        "delta_t2_s": 0.0,
        "internal_model_k": 2,
        "neuromuscular_frequency_rad_s": 10.0,
        "neuromuscular_damping": 0.707,
        "remnant_rms_n": 0.0,
        "remnant_bandwidth_hz": 1.5,
        "remnant_seed": 42,
        "error_rate_method": "low_pass_filtered_derivative",
        "error_rate_filter_cutoff_hz": 3.0,
        "yde_gain": 1.0,
        "max_pilot_output_n": 10.0,
    }
    values.update(updates)
    return HessParameters.model_validate(values)


def test_sample_delay_is_a_real_fifo() -> None:
    delay = SampleDelay(0.03, 0.01)

    assert [delay.step(value) for value in (1.0, 2.0, 3.0, 4.0)] == [
        0.0,
        0.0,
        0.0,
        1.0,
    ]


def test_hess_delay_histories_and_dynamic_state_persist() -> None:
    core = HessPilotCore(_parameters())
    core.reset(0.01)

    outputs = [core.step(float(index), 0.01) for index in range(8)]

    assert core.central_delay_steps == 3
    assert core.trend_delay_steps == 2
    assert outputs[1].error_rate != 0.0
    assert outputs[1].delayed_error_rate == 0.0
    assert outputs[2].delayed_error_rate == 0.0
    assert outputs[3].delayed_error_rate != 0.0
    assert outputs[0].central_delayed_output == 0.0
    assert outputs[6].neuromuscular_output != 0.0
    assert outputs[7].neuromuscular_output != outputs[6].neuromuscular_output


def test_hess_perceptual_deadbands_suppress_subthreshold_chatter() -> None:
    core = HessPilotCore(
        _parameters(
            tau0_s=0.0,
            tau1_s=0.0,
            sigma_threshold=10.0,
            perceptual_error_deadband_deg=0.10,
            perceptual_error_rate_deadband_deg_s=0.20,
        )
    )

    outputs = [core.step(error, 0.1) for error in (0.04, -0.05, 0.08, -0.09)]

    assert all(output.perceived_error_deg == 0.0 for output in outputs)
    assert all(output.perceived_error_rate_deg_s == 0.0 for output in outputs)
    assert all(output.error_control == 0.0 for output in outputs)
    assert all(output.trend_control == 0.0 for output in outputs)


def test_tuned_hess_manifest_does_not_saturate_on_recorded_scale_oscillation() -> None:
    manifest = HessModelManifest.load(Path("configs/control_models/hess/manifest.yaml"))
    parameters = manifest.resolve_parameters(
        profile_id="test-pilot",
        profile_version="1.0.0",
        skill_level="experienced",
    )
    core = HessPilotCore(parameters)
    times = np.arange(0.0, 60.0, 0.1)
    errors = 0.35 * np.sin(2.0 * np.pi * 0.67 * times)

    forces = np.array([core.step(float(error), 0.1).total_pilot_output_n for error in errors])

    saturation_fraction = np.mean(
        np.isclose(np.abs(forces), parameters.max_pilot_output_n)
    )
    assert saturation_fraction < 0.01
    assert np.sqrt(np.mean(forces**2)) < 0.5


def test_hess_core_preserves_unconstrained_force_when_output_is_limited() -> None:
    core = HessPilotCore(
        _parameters(
            tau0_s=0.0,
            tau1_s=0.0,
            sigma_threshold=10.0,
            max_pilot_output_n=0.05,
        )
    )

    result = core.step(10.0, 0.1)

    assert result.pilot_output_limit_hit is True
    assert abs(result.total_pilot_output_n) == pytest.approx(0.05)
    assert abs(result.unconstrained_pilot_output_n) > 0.05
    assert result.pilot_output_clipped_n == pytest.approx(
        result.unconstrained_pilot_output_n - result.total_pilot_output_n
    )


def test_neuromuscular_response_is_stable_and_has_unity_steady_gain() -> None:
    model = NeuromuscularModel(0.01, natural_frequency=10.0, damping_ratio=0.707)

    output = 0.0
    for _ in range(1000):
        output = model.step(1.0, 0.01)

    assert np.all(np.real(model.poles) < 0.0)
    assert output == pytest.approx(1.0, abs=2e-3)


def test_hess_core_rejects_a_changed_or_non_finite_timestep() -> None:
    core = HessPilotCore(_parameters())
    core.reset(0.01)
    core.step(1.0, 0.01)

    with pytest.raises(ValueError, match="fixed timestep"):
        core.step(1.0, 0.02)
    with pytest.raises(ValueError, match="finite"):
        core.step(float("nan"), 0.01)


def test_internal_model_uses_pilot_parameters_without_external_aircraft_state() -> None:
    internal = PilotInternalModel(
        k2_true=0.2,
        t2_true_s=0.35,
        alpha_m=1.3,
        delta_t2_s=-0.05,
        k=2,
    )

    assert internal.k2 == pytest.approx(0.26)
    assert internal.t2_s == pytest.approx(0.30)
    for _ in range(20):
        internal.step(1.0, 0.01)
    assert internal.output > 0.0


def test_sigma_strategies_are_bounded_and_the_logistic_mode_is_continuous() -> None:
    hard = SigmaStrategy("hard_switch", threshold=0.2, beta=10.0)
    assert hard.value(0.19) == 0.0
    assert hard.value(-0.21) == 1.0

    logistic = SigmaStrategy("logistic_blend", threshold=0.2, beta=20.0)
    values = np.array([logistic.value(value) for value in np.linspace(0.0, 1.0, 1000)])
    assert np.all((values >= 0.0) & (values <= 1.0))
    assert np.all(np.diff(values) >= 0.0)
    assert np.max(np.abs(np.diff(values))) < 0.02
    assert logistic.value(0.2) == pytest.approx(0.5)


def test_coloured_remnant_is_seeded_and_approaches_requested_rms() -> None:
    def series(seed: int) -> np.ndarray:
        model = PilotRemnantModel(rms_n=0.02, bandwidth_hz=1.5, seed=seed)
        return np.array([model.step(0.01) for _ in range(3000)])

    first = series(42)
    second = series(42)
    third = series(43)

    assert np.array_equal(first, second)
    assert not np.array_equal(first, third)
    settled = first[500:]
    assert np.corrcoef(settled[:-1], settled[1:])[0, 1] > 0.5
    assert np.sqrt(np.mean(settled**2)) == pytest.approx(0.02, rel=0.25)


def test_hess_parameters_are_strict_finite_and_hashable() -> None:
    first = _parameters()
    second = _parameters()
    assert first.configuration_hash == second.configuration_hash

    with pytest.raises(ValidationError, match="extra_forbidden"):
        HessParameters.model_validate({**first.model_dump(), "invented_gain": 3.47})
    with pytest.raises(ValidationError, match="finite"):
        _parameters(ke=float("inf"))
    with pytest.raises(ValidationError, match="internal-model"):
        _parameters(t2_true_s=0.2, delta_t2_s=-0.2)
