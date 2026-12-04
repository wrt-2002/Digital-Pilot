"""Stateful Hess structural-pilot core reused from ``digital_pilot_platform``.

The source implementation is MIT licensed (see
``docs/licenses/digital-pilot-platform-MIT.txt``). This module preserves its separate error/trend
delays, sigma strategy, Yde, Ypn, Yf, Ym and coloured-remnant ordering. The SciPy-only continuous to
discrete helper is replaced by an equivalent exact two-state zero-order-hold realization using
NumPy so the portable target dependency set remains unchanged.
"""

from __future__ import annotations

import cmath
import hashlib
import math
from collections import deque

import numpy as np
from pydantic import ConfigDict, Field

from digital_pilot.control.hess_config import HessParameters
from digital_pilot.types import FrozenModel


class SampleDelay:
    """A fixed-step FIFO transport delay with zero-valued prehistory."""

    def __init__(self, delay_s: float, dt_s: float) -> None:
        if delay_s < 0.0 or dt_s <= 0.0:
            raise ValueError("delay must be non-negative and dt positive")
        self.delay_s = float(delay_s)
        self.dt_s = float(dt_s)
        self.steps = int(round(self.delay_s / self.dt_s))
        self._queue: deque[float]
        self.reset()

    def reset(self) -> None:
        self._queue = deque([0.0] * self.steps, maxlen=self.steps or None)

    def step(self, value: float) -> float:
        if self.steps == 0:
            return float(value)
        result = self._queue.popleft()
        self._queue.append(float(value))
        return float(result)


class ErrorRateEstimator:
    def __init__(self, method: str, cutoff_hz: float) -> None:
        if method not in {"backward_difference", "low_pass_filtered_derivative"}:
            raise ValueError(f"unsupported error-rate method: {method}")
        if cutoff_hz <= 0.0:
            raise ValueError("derivative cutoff must be positive")
        self.method = method
        self.cutoff_hz = float(cutoff_hz)
        self.reset()

    def reset(self) -> None:
        self.previous_error: float | None = None
        self.filtered_rate = 0.0

    def step(self, error: float, dt_s: float) -> float:
        if dt_s <= 0.0:
            raise ValueError("dt must be positive")
        if self.previous_error is None:
            self.previous_error = float(error)
            self.filtered_rate = 0.0
            return 0.0
        raw = (float(error) - self.previous_error) / dt_s
        self.previous_error = float(error)
        if self.method == "backward_difference":
            self.filtered_rate = raw
        else:
            alpha = 1.0 - math.exp(-2.0 * math.pi * self.cutoff_hz * dt_s)
            self.filtered_rate += alpha * (raw - self.filtered_rate)
        return float(self.filtered_rate)


class SigmaStrategy:
    def __init__(self, mode: str, threshold: float, beta: float) -> None:
        if mode not in {"hard_switch", "logistic_blend"}:
            raise ValueError(f"unsupported sigma mode: {mode}")
        if threshold < 0.0 or beta <= 0.0:
            raise ValueError("sigma threshold must be non-negative and beta positive")
        self.mode = mode
        self.threshold = float(threshold)
        self.beta = float(beta)

    def value(self, error_rate: float, *, threshold: float | None = None) -> float:
        magnitude = abs(float(error_rate))
        threshold = self.threshold if threshold is None else threshold
        if self.mode == "hard_switch":
            return float(magnitude > threshold)
        argument = float(np.clip(self.beta * (magnitude - threshold), -60.0, 60.0))
        return float(1.0 / (1.0 + math.exp(-argument)))


class ProprioceptiveFeedback:
    """Discrete realization of ``Yf = K1*s/(s + 1/T1)``."""

    def __init__(self, k1: float, t1_s: float) -> None:
        if k1 < 0.0 or t1_s <= 0.0:
            raise ValueError("K1 must be non-negative and T1 positive")
        self.k1 = float(k1)
        self.t1_s = float(t1_s)
        self.reset()

    def reset(self) -> None:
        self.low_pass_state = 0.0
        self.output = 0.0

    def step(self, value: float, dt_s: float) -> float:
        if dt_s <= 0.0:
            raise ValueError("dt must be positive")
        alpha = 1.0 - math.exp(-dt_s / self.t1_s)
        self.low_pass_state += alpha * (float(value) - self.low_pass_state)
        self.output = self.k1 * (float(value) - self.low_pass_state)
        return float(self.output)


class PilotInternalModel:
    """Pilot-side ``Ym`` prediction model, independent from the real aircraft."""

    def __init__(
        self,
        k2_true: float,
        t2_true_s: float,
        alpha_m: float,
        delta_t2_s: float,
        k: int,
    ) -> None:
        self.k2_true = float(k2_true)
        self.t2_true_s = float(t2_true_s)
        self.alpha_m = float(alpha_m)
        self.delta_t2_s = float(delta_t2_s)
        self.k = int(k)
        self.k2 = self.alpha_m * self.k2_true
        self.t2_s = self.t2_true_s + self.delta_t2_s
        if self.k < 1 or self.t2_s <= 0.0 or self.k2 <= 0.0:
            raise ValueError("invalid Hess internal-model parameters")
        self.order = max(0, self.k - 1)
        self.reset()

    def reset(self) -> None:
        self.states = np.zeros(self.order, dtype=float)
        self.output = 0.0

    def step(self, pilot_signal: float, dt_s: float) -> float:
        if dt_s <= 0.0:
            raise ValueError("dt must be positive")
        value = float(pilot_signal)
        if self.order == 0:
            self.output = self.k2 * value
            return self.output
        alpha = 1.0 - math.exp(-dt_s / self.t2_s)
        for index in range(self.order):
            target = value if index == 0 else self.states[index - 1]
            self.states[index] += alpha * (target - self.states[index])
        self.output = self.k2 * (self.t2_s**self.order) * self.states[-1]
        return float(self.output)


class PilotRemnantModel:
    """Reproducible first-order coloured pilot remnant with target steady RMS."""

    def __init__(self, rms_n: float, bandwidth_hz: float, seed: int) -> None:
        if rms_n < 0.0 or bandwidth_hz <= 0.0:
            raise ValueError("remnant RMS must be non-negative and bandwidth positive")
        self.rms_n = float(rms_n)
        self.bandwidth_hz = float(bandwidth_hz)
        self.seed = int(seed)
        self.reset()

    def reset(self) -> None:
        self.rng = np.random.default_rng(self.seed)
        self.output = 0.0

    def step(self, dt_s: float) -> float:
        if dt_s <= 0.0:
            raise ValueError("dt must be positive")
        pole = math.exp(-2.0 * math.pi * self.bandwidth_hz * dt_s)
        innovation_gain = self.rms_n * math.sqrt(max(0.0, 1.0 - pole * pole))
        self.output = pole * self.output + innovation_gain * self.rng.normal()
        return float(self.output)


class NeuromuscularModel:
    """Exact-ZOH discrete second-order unity-gain neuromuscular dynamics."""

    def __init__(
        self,
        dt_s: float,
        natural_frequency: float = 10.0,
        damping_ratio: float = 0.707,
    ) -> None:
        if dt_s <= 0.0 or natural_frequency <= 0.0 or damping_ratio <= 0.0:
            raise ValueError("neuromuscular timestep, frequency and damping must be positive")
        self.dt_s = float(dt_s)
        self.damping_ratio = float(damping_ratio)
        self.set_frequency(float(natural_frequency))
        self.state = np.zeros(2, dtype=float)
        self.output = 0.0
        self.input = 0.0

    def set_frequency(self, omega: float) -> None:
        """Re-discretize the dynamics in the same position/velocity coordinates."""
        self.denominator = np.asarray(
            [1.0, 2.0 * self.damping_ratio * omega, omega**2], dtype=float
        )
        continuous_a = np.asarray(
            [[0.0, 1.0], [-(omega**2), -2.0 * self.damping_ratio * omega]], dtype=float
        )
        continuous_b = np.asarray([[0.0], [omega**2]], dtype=float)
        self.a = self._matrix_exponential_2x2(continuous_a, self.dt_s)
        identity = np.eye(2, dtype=float)
        self.b = np.linalg.solve(continuous_a, (self.a - identity) @ continuous_b)
        self.natural_frequency = omega

    @staticmethod
    def _matrix_exponential_2x2(matrix: np.ndarray, dt_s: float) -> np.ndarray:
        half_trace = 0.5 * float(np.trace(matrix))
        determinant = float(np.linalg.det(matrix))
        delta = cmath.sqrt(half_trace * half_trace - determinant)
        shifted = matrix.astype(complex) - half_trace * np.eye(2, dtype=complex)
        factor: complex
        if abs(delta) < 1.0e-12:
            factor = complex(dt_s)
        else:
            factor = cmath.sinh(delta * dt_s) / delta
        result = math.exp(half_trace * dt_s) * (
            cmath.cosh(delta * dt_s) * np.eye(2, dtype=complex) + factor * shifted
        )
        return np.asarray(np.real_if_close(result, tol=1000), dtype=float)

    def reset(self) -> None:
        self.state[:] = 0.0
        self.output = 0.0
        self.input = 0.0

    def step(self, command: float, dt_s: float) -> float:
        if not math.isclose(dt_s, self.dt_s, rel_tol=1.0e-9, abs_tol=1.0e-12):
            raise ValueError("NeuromuscularModel requires its configured fixed timestep")
        self.input = float(command)
        self.state = self.a @ self.state + self.b[:, 0] * self.input
        self.output = float(self.state[0])
        return self.output

    @property
    def poles(self) -> np.ndarray:
        return np.roots(self.denominator)


class HessStepResult(FrozenModel):
    tracking_error_deg: float
    perceived_error_deg: float
    error_rate: float
    delayed_error_rate: float
    perceived_error_rate_deg_s: float
    sigma: float = Field(ge=0.0, le=1.0)
    error_control: float
    trend_control: float
    strategy_control: float
    decision_output: float
    central_delayed_output: float
    local_feedback_output: float
    neuromuscular_input: float
    neuromuscular_output: float
    internal_model_output: float
    deterministic_pilot_output_n: float
    pilot_remnant_n: float
    unconstrained_pilot_output_n: float
    total_pilot_output_n: float
    pilot_output_limit_hit: bool
    pilot_output_clipped_n: float


class HessRuntimeModulation(FrozenModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)

    ke_multiplier: float = Field(default=1.0, gt=0, le=5)
    sigma_threshold_multiplier: float = Field(default=1.0, gt=0, le=5)
    neuromuscular_freq_multiplier: float = Field(default=1.0, gt=0, le=3)
    remnant_multiplier: float = Field(default=1.0, ge=0, le=5)

    @property
    def configuration_hash(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


_IDENTITY_MODULATION = HessRuntimeModulation()


class HessPilotCore:
    """Causal discrete Hess central controller and local execution loop."""

    def __init__(self, parameters: HessParameters) -> None:
        self.parameters = parameters
        self._dt_s: float | None = None
        self.last_result: HessStepResult | None = None
        self.last_deterministic_output = 0.0
        self.last_internal_model_output = 0.0

    @property
    def central_delay_steps(self) -> int:
        return self.central_delay.steps if self._dt_s is not None else 0

    @property
    def trend_delay_steps(self) -> int:
        return self.trend_delay.steps if self._dt_s is not None else 0

    def reset(self, dt_s: float) -> None:
        if not math.isfinite(dt_s) or dt_s <= 0.0:
            raise ValueError("Hess timestep must be finite and positive")
        self._dt_s = float(dt_s)
        parameters = self.parameters
        self.error_rate_estimator = ErrorRateEstimator(
            parameters.error_rate_method, parameters.error_rate_filter_cutoff_hz
        )
        self.trend_delay = SampleDelay(parameters.tau1_s, dt_s)
        self.central_delay = SampleDelay(parameters.tau0_s, dt_s)
        self.sigma_strategy = SigmaStrategy(
            parameters.sigma_mode, parameters.sigma_threshold, parameters.sigma_beta
        )
        self.internal_model = PilotInternalModel(
            parameters.k2_true,
            parameters.t2_true_s,
            parameters.alpha_m,
            parameters.delta_t2_s,
            parameters.internal_model_k,
        )
        self.proprioceptive = ProprioceptiveFeedback(parameters.k1, parameters.t1_s)
        self.neuromuscular = NeuromuscularModel(
            dt_s,
            parameters.neuromuscular_frequency_rad_s,
            parameters.neuromuscular_damping,
        )
        self.remnant = PilotRemnantModel(
            parameters.remnant_rms_n,
            parameters.remnant_bandwidth_hz,
            parameters.remnant_seed,
        )
        self.last_deterministic_output = 0.0
        self.last_internal_model_output = 0.0
        self.last_result = None

    def step(self, tracking_error_deg: float, dt_s: float) -> HessStepResult:
        return self._step(tracking_error_deg, dt_s, None)

    def step_modulated(
        self,
        tracking_error_deg: float,
        dt_s: float,
        modulation: HessRuntimeModulation | None = None,
    ) -> HessStepResult:
        if isinstance(tracking_error_deg, bool) or isinstance(dt_s, bool):
            raise ValueError("Hess error and timestep must be numeric")
        if modulation is None or modulation == _IDENTITY_MODULATION:
            return self.step(tracking_error_deg, dt_s)
        return self._step(tracking_error_deg, dt_s, modulation)

    def _step(
        self, tracking_error_deg: float, dt_s: float, modulation: HessRuntimeModulation | None
    ) -> HessStepResult:
        if not math.isfinite(tracking_error_deg) or not math.isfinite(dt_s):
            raise ValueError("Hess error and timestep must be finite")
        if self._dt_s is None:
            self.reset(dt_s)
        assert self._dt_s is not None
        if not math.isclose(dt_s, self._dt_s, rel_tol=1.0e-9, abs_tol=1.0e-12):
            raise ValueError("HessPilotCore requires a fixed timestep")

        perceived_error = self._apply_deadband(
            tracking_error_deg,
            self.parameters.perceptual_error_deadband_deg,
        )
        error_rate = self.error_rate_estimator.step(perceived_error, dt_s)
        delayed_error_rate = self.trend_delay.step(error_rate)
        perceived_error_rate = self._apply_deadband(
            delayed_error_rate,
            self.parameters.perceptual_error_rate_deadband_deg_s,
        )
        nominal_frequency = self.parameters.neuromuscular_frequency_rad_s
        cached_frequency = self.neuromuscular.natural_frequency
        if modulation is None:
            if nominal_frequency != cached_frequency:
                self.neuromuscular.set_frequency(nominal_frequency)
            sigma = self.sigma_strategy.value(perceived_error_rate)
            error_control = self.parameters.ke * perceived_error
        else:
            frequency = nominal_frequency * modulation.neuromuscular_freq_multiplier
            if abs(frequency - cached_frequency) > 0.05:
                self.neuromuscular.set_frequency(frequency)
            sigma = self.sigma_strategy.value(
                perceived_error_rate,
                threshold=self.parameters.sigma_threshold * modulation.sigma_threshold_multiplier,
            )
            error_control = (self.parameters.ke * modulation.ke_multiplier) * perceived_error
        trend_control = self.parameters.kedot * perceived_error_rate
        strategy_control = (1.0 - sigma) * error_control + sigma * trend_control
        decision_output = self.parameters.yde_gain * strategy_control
        central_delayed_output = self.central_delay.step(decision_output)

        local_feedback_input = self.last_deterministic_output + self.last_internal_model_output
        local_feedback = self.proprioceptive.step(local_feedback_input, dt_s)
        neuromuscular_input = central_delayed_output - local_feedback
        deterministic = self.neuromuscular.step(neuromuscular_input, dt_s)
        internal_model_output = self.internal_model.step(deterministic, dt_s)
        remnant = self.remnant.step(dt_s)
        if modulation is not None:
            remnant *= modulation.remnant_multiplier
        unconstrained_total = float(deterministic + remnant)
        total = float(
            np.clip(
                unconstrained_total,
                -self.parameters.max_pilot_output_n,
                self.parameters.max_pilot_output_n,
            )
        )
        output_limit_hit = not math.isclose(
            total,
            unconstrained_total,
            rel_tol=0.0,
            abs_tol=1.0e-12,
        )
        self.last_deterministic_output = float(deterministic)
        self.last_internal_model_output = float(internal_model_output)
        result = HessStepResult(
            tracking_error_deg=float(tracking_error_deg),
            perceived_error_deg=float(perceived_error),
            error_rate=float(error_rate),
            delayed_error_rate=float(delayed_error_rate),
            perceived_error_rate_deg_s=float(perceived_error_rate),
            sigma=float(sigma),
            error_control=float(error_control),
            trend_control=float(trend_control),
            strategy_control=float(strategy_control),
            decision_output=float(decision_output),
            central_delayed_output=float(central_delayed_output),
            local_feedback_output=float(local_feedback),
            neuromuscular_input=float(neuromuscular_input),
            neuromuscular_output=float(deterministic),
            internal_model_output=float(internal_model_output),
            deterministic_pilot_output_n=float(deterministic),
            pilot_remnant_n=float(remnant),
            unconstrained_pilot_output_n=unconstrained_total,
            total_pilot_output_n=total,
            pilot_output_limit_hit=output_limit_hit,
            pilot_output_clipped_n=unconstrained_total - total,
        )
        self.last_result = result
        return result

    @staticmethod
    def _apply_deadband(value: float, threshold: float) -> float:
        """Continuous deadband matching a pilot's finite perception threshold."""

        magnitude = abs(float(value))
        if magnitude <= threshold:
            return 0.0
        return math.copysign(magnitude - threshold, value)
