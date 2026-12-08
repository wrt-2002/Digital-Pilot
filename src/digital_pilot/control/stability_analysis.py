"""Quasi-linear structural-pilot stability and coherent time-domain checks."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Literal, cast

import numpy as np
from numpy.typing import NDArray
from pydantic import Field, field_validator

from digital_pilot.control.hess_config import HessModelManifest, HessParameters
from digital_pilot.control.hess_core import HessPilotCore, HessRuntimeModulation, SigmaStrategy
from digital_pilot.control.hess_yaw import HessYawConfig, HessYawMapping, hess_contract_input
from digital_pilot.control.perceptual_gate import (
    CHANNELS,
    AsynchronousPerceptualGate,
    ChannelName,
    PerceptualChannelConfig,
    PerceptualGateConfig,
    SPMContract,
    finite_number,
)
from digital_pilot.control.roll_config import HessRollManifest
from digital_pilot.control.tactical_scheduler import TacticalSchedulerConfig

Proficiency = Literal["Skilled", "Novice"]
Axis = Literal["pitch", "roll", "yaw"]
FloatArray = NDArray[np.float64]
ComplexArray = NDArray[np.complex128]

PITCH_GAIN_DEG_PER_RATIO = 18.0
PITCH_NATURAL_FREQUENCY_RAD_S = 4.5
PITCH_DAMPING_RATIO = 0.70
PITCH_MAPPING_RATIO_PER_N = 0.10


class LinearizedPlant(SPMContract):
    axis: Axis
    gain: float = Field(gt=0)
    time_constant_s: float = Field(default=0.14, gt=0)
    natural_frequency_rad_s: float = Field(default=PITCH_NATURAL_FREQUENCY_RAD_S, gt=0)
    damping_ratio: float = Field(default=PITCH_DAMPING_RATIO, gt=0)

    def response(self, omega: FloatArray) -> ComplexArray:
        s = 1j * omega
        if self.axis == "roll":
            # Identified roll rate is integrated to obtain bank angle.
            return cast(ComplexArray, self.gain / (s * (1 + self.time_constant_s * s)))
        normalized = s / self.natural_frequency_rad_s
        return cast(
            ComplexArray, self.gain / (1 + 2 * self.damping_ratio * normalized + normalized**2)
        )


class StabilityCase(SPMContract):
    proficiency: Proficiency
    parameters: HessParameters
    plant: LinearizedPlant
    mapping_ratio_per_n: float = Field(gt=0)
    scan_interval_s: float = Field(ge=0, le=5)
    urgency: float = Field(default=1, ge=0, le=1)
    amplitude_deg: float = Field(default=1, gt=0)
    extrapolation_weight: float = Field(default=0.6, ge=0, le=1)
    extrapolation_decay_s: float = Field(default=0.8, gt=0)

    @field_validator("parameters", mode="before")
    @classmethod
    def strict_parameters(cls, value: object) -> HessParameters:
        return HessParameters.model_validate(hess_contract_input(value), strict=True)


class LoopStabilitySummary(SPMContract):
    crossover_frequency_rad_s: float | None
    phase_margin_deg: float | None
    phase_crossover_frequency_rad_s: float | None
    gain_margin_db: float | None
    closed_loop_peak_resonance_db: float
    pio_susceptible: bool


class StabilityGridPoint(SPMContract):
    scan_interval_s: float
    urgency: float
    skilled: LoopStabilitySummary
    novice: LoopStabilitySummary


def benchmark_pitch_parameters(root: Path) -> HessParameters:
    return (
        HessModelManifest.load(root / "configs/control_models/hess/manifest.yaml")
        .resolve_parameters(profile_id="ast-1a", profile_version="1.0.0", skill_level="nominal")
        .model_copy(update={"sigma_threshold": 2.5, "kedot": 0.12})
    )


def proficiency_parameters(base: HessParameters, proficiency: Proficiency) -> HessParameters:
    novice = proficiency == "Novice"
    return base.model_copy(
        update={
            "skill_mode": "novice" if novice else "expert",
            "skill_level": 0.15 if novice else 0.85,
            "tau0_s": 0.22 if novice else 0.14,
            "tau1_s": 0.12 if novice else 0.08,
            "alpha_m": 0.76 if novice else 0.98,
            "delta_t2_s": 0.12 if novice else 0.01,
            "perceptual_error_deadband_deg": 0.25 if novice else 0.08,
            "perceptual_error_rate_deadband_deg_s": 0.40 if novice else 0.15,
            "remnant_rms_n": 0.025 if novice else 0.006,
        }
    )


def load_stability_cases(root: Path) -> dict[Axis, tuple[StabilityCase, StabilityCase]]:
    pitch = benchmark_pitch_parameters(root)
    roll = HessRollManifest.load(
        root / "configs/control_models/hess_roll/c172-bank-identified.yaml"
    )
    path = root / "configs/calibrations/hess_roll/c172-20261018/identification.json"
    # Use the first accepted positive doublet, ID04.
    archive = json.loads(path.read_text(encoding="utf-8"))
    identified = next(
        entry["identification"]
        for entry in archive["runs"]
        if entry["accepted"] and entry["identification"]["input_sign"] == 1
    )
    roll_gain = roll.mapping.gain_ratio_per_n
    assert roll_gain is not None
    yaw = HessYawConfig(parameters=pitch, mapping=HessYawMapping(gain_ratio_per_n=0.10, sign=1))
    yaw_gain = yaw.mapping.gain_ratio_per_n
    assert yaw_gain is not None
    # Freeze track, bank and airspeed at 75 kt in the surrogate: beta = -heading.
    # 0.23 psi'' + psi' + 2.7 psi = 21 rudder (degrees, seconds).
    yaw_plant = LinearizedPlant(
        axis="yaw",
        gain=21.0 / 2.7,
        natural_frequency_rad_s=math.sqrt(2.7 / 0.23),
        damping_ratio=0.5 / math.sqrt(2.7 * 0.23),
    )
    pitch_plant = LinearizedPlant(axis="pitch", gain=PITCH_GAIN_DEG_PER_RATIO)
    roll_plant = LinearizedPlant(
        axis="roll",
        gain=identified["steady_rate_gain_deg_s_per_ratio"],
        time_constant_s=identified["time_constant_s"],
    )

    def pair(
        parameters: HessParameters, plant: LinearizedPlant, mapping: float
    ) -> tuple[StabilityCase, StabilityCase]:
        return (
            StabilityCase(
                proficiency="Skilled",
                parameters=proficiency_parameters(parameters, "Skilled"),
                plant=plant,
                mapping_ratio_per_n=mapping,
                scan_interval_s=0.22,
            ),
            StabilityCase(
                proficiency="Novice",
                parameters=proficiency_parameters(parameters, "Novice"),
                plant=plant,
                mapping_ratio_per_n=mapping,
                scan_interval_s=0.45,
            ),
        )

    return {
        "pitch": pair(pitch, pitch_plant, PITCH_MAPPING_RATIO_PER_N),
        "roll": pair(roll.parameters, roll_plant, roll_gain),
        "yaw": pair(yaw.parameters, yaw_plant, yaw_gain),
    }


def deadband_describing_function(amplitude: float, deadband: float) -> float:
    amplitude = finite_number(amplitude, "amplitude")
    deadband = finite_number(deadband, "deadband")
    if min(amplitude, deadband) < 0:
        raise ValueError("Amplitude and deadband must be nonnegative")
    if amplitude <= deadband:
        return 0.0
    ratio = deadband / amplitude
    gain = 1 - (2 / math.pi) * (math.asin(ratio) + ratio * math.sqrt(1 - ratio**2))
    return max(0.0, gain)


def _numeric_vector(values: object, name: str) -> FloatArray:
    array = np.asarray(values)
    if (
        array.ndim != 1
        or array.size == 0
        or array.dtype.kind not in "iuf"
        or not np.all(np.isfinite(array))
        or (
            not isinstance(values, np.ndarray)
            and any(
                isinstance(value, (bool, np.bool_)) for value in np.asarray(values, dtype=object)
            )
        )
    ):
        raise ValueError(f"{name} must be a nonempty finite real vector")
    return cast(FloatArray, np.asarray(array, dtype=np.float64))


def scan_hold_response(omega_rad_s: np.ndarray, scan_interval_s: float) -> ComplexArray:
    omega = _numeric_vector(omega_rad_s, "frequency")
    interval = finite_number(scan_interval_s, "scan interval")
    if interval < 0:
        raise ValueError("Scan interval must be nonnegative")
    half_phase = 0.5 * omega * interval
    return cast(ComplexArray, np.exp(-1j * half_phase) * np.sinc(half_phase / np.pi))


def _urgency_modulation(case: StabilityCase) -> HessRuntimeModulation:
    cfg = (
        TacticalSchedulerConfig.novice()
        if case.proficiency == "Novice"
        else TacticalSchedulerConfig.skilled()
    )
    u = case.urgency
    return HessRuntimeModulation(
        ke_multiplier=1 + cfg.ke_urgency_gain * u,
        sigma_threshold_multiplier=max(0.1, 1 - cfg.sigma_urgency_gain * u),
        neuromuscular_freq_multiplier=1 + cfg.neuromuscular_urgency_gain * u,
        remnant_multiplier=1 + cfg.remnant_urgency_gain * u,
    )


def pilot_frequency_response(case: StabilityCase, omega_rad_s: np.ndarray) -> ComplexArray:
    omega = _numeric_vector(omega_rad_s, "frequency")
    p, modulation = case.parameters, _urgency_modulation(case)
    s = 1j * omega
    nd = deadband_describing_function(case.amplitude_deg, p.perceptual_error_deadband_deg)
    rate_rms = case.amplitude_deg * omega * nd / math.sqrt(2)
    strategy = SigmaStrategy(p.sigma_mode, p.sigma_threshold, p.sigma_beta)
    threshold = p.sigma_threshold * modulation.sigma_threshold_multiplier
    sigma = np.array([strategy.value(rate, threshold=threshold) for rate in rate_rms])
    derivative = s * np.exp(-s * p.tau1_s)
    if p.error_rate_method == "low_pass_filtered_derivative":
        derivative = derivative / (1 + s / (2 * np.pi * p.error_rate_filter_cutoff_hz))
    central = (
        p.yde_gain
        * np.exp(-s * p.tau0_s)
        * ((1 - sigma) * p.ke * modulation.ke_multiplier + sigma * p.kedot * derivative)
    )
    wn = p.neuromuscular_frequency_rad_s * modulation.neuromuscular_freq_multiplier
    ypn = wn**2 / (s**2 + 2 * p.neuromuscular_damping * wn * s + wn**2)
    ym = p.alpha_m * p.k2_true / (1 + s * (p.t2_true_s + p.delta_t2_s)) ** (p.internal_model_k - 1)
    yf = p.k1 * s / (s + 1 / p.t1_s)
    core = central * ypn / (1 + ypn * (1 + ym) * yf)
    interval = case.scan_interval_s
    if interval and case.extrapolation_weight:
        # Average exp(-age/tau) times the current minus sampled prediction.
        decay = 1 / case.extrapolation_decay_s
        age_kernel = -np.expm1(-decay * interval) / (decay * interval) + np.expm1(
            -(decay + s) * interval
        ) / ((decay + s) * interval)
        core = core / (1 + core * case.extrapolation_weight * ym * age_kernel)
    return cast(
        ComplexArray, case.mapping_ratio_per_n * nd * scan_hold_response(omega, interval) * core
    )


def frequency_grid() -> FloatArray:
    return np.geomspace(0.05, 15, 200)


def loop_frequency_response(case: StabilityCase, omega_rad_s: np.ndarray) -> ComplexArray:
    omega = _numeric_vector(omega_rad_s, "frequency")
    if np.any(omega <= 0):
        raise ValueError("Loop frequencies must be positive")
    return pilot_frequency_response(case, omega) * case.plant.response(omega)


def _db(magnitude: np.ndarray) -> FloatArray:
    return cast(FloatArray, 20 * np.log10(np.maximum(magnitude, np.finfo(float).tiny)))


def _crossings(
    log_omega: FloatArray, curve: FloatArray, other: FloatArray, level: float
) -> list[tuple[float, float]]:
    indexes = np.flatnonzero((curve[:-1] > level) != (curve[1:] > level))
    crossings = []
    for i in indexes:
        fraction = (level - curve[i]) / (curve[i + 1] - curve[i])
        crossings.append(
            (
                math.exp(log_omega[i] + fraction * (log_omega[i + 1] - log_omega[i])),
                float(other[i] + fraction * (other[i + 1] - other[i])),
            )
        )
    return crossings


def analyze_stability(case: StabilityCase) -> LoopStabilitySummary:
    omega = frequency_grid()
    loop = loop_frequency_response(case, omega)
    return _summarize_loop(omega, loop)


def _summarize_loop(omega: FloatArray, loop: ComplexArray) -> LoopStabilitySummary:
    log_omega = np.log(omega)
    mag = _db(np.abs(loop))
    phase = np.rad2deg(np.unwrap(np.angle(loop)))
    unity = _crossings(log_omega, mag, phase, 0.0)
    phase_crossings = [
        crossing
        for level in range(-180, math.floor(float(phase.min())) - 1, -360)
        for crossing in _crossings(log_omega, phase, mag, float(level))
    ]
    wc, phase_at_wc = min(unity, key=lambda row: row[1], default=(None, None))
    wp, gain_at_wp = max(phase_crossings, key=lambda row: row[1], default=(None, None))
    margin = None if phase_at_wc is None else 180 + phase_at_wc
    peak = float(np.max(mag - _db(np.abs(1 + loop))))
    return LoopStabilitySummary(
        crossover_frequency_rad_s=wc,
        phase_margin_deg=margin,
        phase_crossover_frequency_rad_s=wp,
        gain_margin_db=None if gain_at_wp is None else -gain_at_wp,
        closed_loop_peak_resonance_db=peak,
        pio_susceptible=(margin is not None and margin < 15) or peak > 6,
    )


def empirical_describing_function(
    case: StabilityCase,
    omega_rad_s: float,
    *,
    dt_s: float = 0.005,
    settle_cycles: int = 4,
    measure_cycles: int = 6,
) -> complex:
    """Extract the inceptor fundamental after exciting the actual gate and Hess core.

    The integration step is adjusted slightly to place the sinusoid exactly on an FFT bin.
    The gate still refreshes on delivered samples, as it does in the controller.
    """
    omega = finite_number(omega_rad_s, "frequency")
    dt = finite_number(dt_s, "dt_s")
    if min(omega, dt) <= 0 or any(
        type(cycles) is not int or cycles < 1 for cycles in (settle_cycles, measure_cycles)
    ):
        raise ValueError("Frequency, timestep and integer cycle counts must be positive")
    period = 2 * math.pi / omega
    samples_per_cycle = round(period / dt)
    if samples_per_cycle < 16:
        raise ValueError("Use at least 16 samples per excitation cycle")
    dt = period / samples_per_cycle
    p = case.parameters
    channel = PerceptualChannelConfig(
        base_scan_interval_s=case.scan_interval_s or dt,
        deadband=p.perceptual_error_deadband_deg,
        extrapolation_weight=case.extrapolation_weight,
        extrapolation_decay_s=case.extrapolation_decay_s,
    )
    gate = AsynchronousPerceptualGate(
        PerceptualGateConfig(
            enabled=case.scan_interval_s > 0,
            channels={key: channel for key in CHANNELS},
        )
    )
    core = HessPilotCore(
        p.model_copy(update={"perceptual_error_deadband_deg": 0.0, "remnant_rms_n": 0.0})
    )
    modulation = _urgency_modulation(case)
    start = settle_cycles * samples_per_cycle
    end = start + measure_cycles * samples_per_cycle
    excitation = case.amplitude_deg * np.sin(omega * dt * np.arange(end))
    output = np.empty(end - start)
    errors: dict[ChannelName, float] = dict.fromkeys(CHANNELS, 0.0)
    predictions = errors.copy()
    for index, value in enumerate(excitation):
        axis = case.plant.axis
        errors[axis] = float(value)
        predictions[axis] = core.last_internal_model_output
        sensed = gate.step(errors, predictions, dt)[axis]
        force = core.step_modulated(sensed.perceived_error, dt, modulation).total_pilot_output_n
        if index >= start:
            output[index - start] = case.mapping_ratio_per_n * force
    return complex(
        np.fft.rfft(output)[measure_cycles] / np.fft.rfft(excitation[start:])[measure_cycles]
    )


def stability_grid_sweep(
    skilled: StabilityCase,
    novice: StabilityCase,
    scan_intervals_s: np.ndarray | None = None,
    urgencies: np.ndarray | None = None,
) -> tuple[StabilityGridPoint, ...]:
    if (
        skilled.proficiency != "Skilled"
        or novice.proficiency != "Novice"
        or (skilled.plant.axis != novice.plant.axis)
    ):
        raise ValueError("Provide Skilled and Novice cases for the same aircraft axis")
    scans = (
        np.linspace(0.05, 1, 20)
        if scan_intervals_s is None
        else _numeric_vector(scan_intervals_s, "scan intervals")
    )
    levels = np.linspace(0, 1, 11) if urgencies is None else _numeric_vector(urgencies, "urgencies")
    return tuple(
        StabilityGridPoint(
            scan_interval_s=scan,
            urgency=urgency,
            skilled=analyze_stability(
                StabilityCase.model_validate(
                    {**skilled.model_dump(), "scan_interval_s": scan, "urgency": urgency}
                )
            ),
            novice=analyze_stability(
                StabilityCase.model_validate(
                    {**novice.model_dump(), "scan_interval_s": scan, "urgency": urgency}
                )
            ),
        )
        for scan in scans
        for urgency in levels
    )


class AlphaScanPoint(SPMContract):
    scan_interval_s: float
    alpha_m: float
    skilled: LoopStabilitySummary
    novice: LoopStabilitySummary


BoundaryCriterion = Literal["phase_margin_deg", "closed_loop_peak_resonance_db"]


class PioBoundaryPoint(SPMContract):
    proficiency: Proficiency
    criterion: BoundaryCriterion
    scan_interval_s: float
    alpha_m: float


class AlphaScanSweep(SPMContract):
    points: tuple[AlphaScanPoint, ...]
    boundaries: tuple[PioBoundaryPoint, ...]


def _alpha_response(case: StabilityCase, scan: float, alpha: float) -> LoopStabilitySummary:
    params = case.parameters.model_copy(update={"alpha_m": alpha})
    result = analyze_stability(
        case.model_copy(update={"parameters": params, "scan_interval_s": scan})
    )
    margin = result.phase_margin_deg
    return result.model_copy(
        update={
            "pio_susceptible": (margin is not None and margin <= 0)
            or result.closed_loop_peak_resonance_db >= 6
        }
    )


def _boundary_on_edge(
    case: StabilityCase,
    profile: str,
    left: AlphaScanPoint,
    right: AlphaScanPoint,
    field: BoundaryCriterion,
    level: float,
) -> PioBoundaryPoint | None:
    left_value = getattr(getattr(left, profile), field)
    right_value = getattr(getattr(right, profile), field)
    if (
        left_value is None
        or right_value is None
        or (left_value - level) * (right_value - level) > 0
    ):
        return None
    # Refine against the analytical response. A crossover branch jump is not a root.
    lo, hi = 0.0, 1.0
    for _ in range(26):
        fraction = (lo + hi) / 2
        ts = left.scan_interval_s + fraction * (right.scan_interval_s - left.scan_interval_s)
        gain = left.alpha_m + fraction * (right.alpha_m - left.alpha_m)
        value = getattr(_alpha_response(case, ts, gain), field)
        if value is None:
            break
        if abs(value - level) < 1e-5:
            return PioBoundaryPoint(
                proficiency=case.proficiency, criterion=field, scan_interval_s=ts, alpha_m=gain
            )
        if (value - level) * (left_value - level) > 0:
            lo = fraction
        else:
            hi = fraction
    return None


def alpha_scan_grid_sweep(skilled: StabilityCase, novice: StabilityCase) -> AlphaScanSweep:
    """Find threshold contours on horizontal and vertical edges of the analytic grid."""
    if (skilled.proficiency, novice.proficiency) != ("Skilled", "Novice") or (
        skilled.plant != novice.plant
    ):
        raise ValueError("Provide a skilled/novice pair for the same plant")
    points: dict[tuple[int, int], AlphaScanPoint] = {}
    boundaries: set[PioBoundaryPoint] = set()
    levels: tuple[tuple[BoundaryCriterion, float], ...] = (
        ("phase_margin_deg", 0.0),
        ("closed_loop_peak_resonance_db", 6.0),
    )
    for i in range(13):
        for j in range(10):
            ts, alpha = (10 + 5 * i) / 100, (60 + 5 * j) / 100
            point = AlphaScanPoint(
                scan_interval_s=ts,
                alpha_m=alpha,
                skilled=_alpha_response(skilled, ts, alpha),
                novice=_alpha_response(novice, ts, alpha),
            )
            points[i, j] = point
            for key in ((i - 1, j), (i, j - 1)):
                if key not in points:
                    continue
                left = points[key]
                for case, profile in ((skilled, "skilled"), (novice, "novice")):
                    for field, level in levels:
                        root = _boundary_on_edge(case, profile, left, point, field, level)
                        if root is not None:
                            boundaries.add(root)
    return AlphaScanSweep(
        points=tuple(points.values()),
        boundaries=tuple(
            sorted(
                boundaries, key=lambda p: (p.proficiency, p.criterion, p.alpha_m, p.scan_interval_s)
            )
        ),
    )
