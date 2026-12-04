"""Offline CYKF 26 longitudinal recordings, identification and shadow evaluation.

Calibration captures carry exogenous pitch, bank and heading targets under
hitl.reference_{pitch,roll,yaw}_deg in the snapshot. Flight tests use runway
guidance derived from the recorded aircraft state. All clocks are in seconds.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import BeforeValidator, Field, ValidationError, field_validator, model_validator

from digital_pilot.ast_presim import (
    AXES,
    CYKF_26,
    FIDELITY,
    FT_TO_M,
    GLIDE_SLOPE,
    AstBenchmarkScenario,
    AstTrialMetrics,
    AstTrialSample,
    CoupledC172PreSimPlant,
    G,
    ScenarioId,
    Severity,
    _pilot_config,
    compute_trial_metrics,
    glide_agl_ft,
    load_benchmark_scenarios,
    wasserstein_1d,
)
from digital_pilot.control.c172_ias import ast_control_ias
from digital_pilot.control.four_axis_spm import (
    FourAxisPilotController,
    FourAxisScheduleOverride,
)
from digital_pilot.control.hess_config import HessParameters
from digital_pilot.control.hess_core import HessPilotCore, NeuromuscularModel
from digital_pilot.control.lateral_guidance import clip
from digital_pilot.control.lateral_state import number, on_ground, wrapped_degrees
from digital_pilot.control.perceptual_gate import (
    CHANNELS,
    AsynchronousPerceptualGate,
    ChannelName,
    PerceptualChannelConfig,
    PerceptualGateConfig,
    SPMContract,
    finite_number,
)
from digital_pilot.control.roll_config import LateralIntent
from digital_pilot.control.stability_analysis import benchmark_pitch_parameters
from digital_pilot.control.tactical_scheduler import (
    TacticalControlMode,
    TacticalModeAndAttentionScheduler,
    TacticalScheduleDirective,
    TacticalSchedulerConfig,
)
from digital_pilot.full_mission import (
    ClosedLoopMissionController,
    FullMissionConfig,
    MissionGuidance,
    MissionPhaseState,
)
from digital_pilot.types import AircraftStateSnapshot, ControlOutput

Stage = Literal["session1_novice", "session2_trained"]
Split = Literal["identification_train", "out_of_sample_test"]
HitlScenarioId = ScenarioId | Literal["CALIB_STEP_MULTISINE"]
AOI = Literal[
    "airspeed_indicator",
    "attitude_indicator",
    "heading_indicator",
    "windshield_runway",
    "throttle_trim_quadrant",
    "other",
    "blink_lost",
]
EvaluatedModel = Literal["DM-4Axis-SPM", "M0_PID", "M1_Vanilla_Hess"]
Inceptor = Literal["pitch", "roll", "yaw", "throttle", "trim", "flaps"]


def _reject_numpy_bool(value: object) -> object:
    if isinstance(value, np.bool_):
        raise ValueError("Expected a numeric measurement")
    return value


Real = Annotated[float, BeforeValidator(_reject_numpy_bool)]
Ratio = Annotated[Real, Field(ge=0, le=1)]
SignedRatio = Annotated[Real, Field(ge=-1, le=1)]
Nonnegative = Annotated[Real, Field(ge=0)]
ParticipantCode = Annotated[str, Field(pattern=r"^P[0-9]{2,12}$")]
TrialId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")]
FloatArray = NDArray[np.float64]
MODELS: tuple[EvaluatedModel, ...] = ("DM-4Axis-SPM", "M0_PID", "M1_Vanilla_Hess")
CALIBRATION: Literal["CALIB_STEP_MULTISINE"] = "CALIB_STEP_MULTISINE"
SCENARIOS: tuple[ScenarioId, ...] = (
    "AST_1A_CALM_TAKEOFF",
    "AST_1B_CROSSWIND_TAKEOFF",
    "AST_2A_HIGH_ENERGY_OFFSET_APPROACH",
    "AST_2B_CROSSWIND_GUST_APPROACH",
)
ANGULAR_AXES: tuple[ChannelName, ...] = ("pitch", "roll", "yaw")
AOI_FOR_CHANNEL: dict[ChannelName, AOI] = {
    "pitch": "attitude_indicator",
    "roll": "attitude_indicator",
    "yaw": "heading_indicator",
    "airspeed": "airspeed_indicator",
}
LEAKAGE_ERROR = (
    "Data leakage prohibited: out-of-sample test trials cannot be used for identification"
)
ROOT = Path(__file__).resolve().parents[2]
NUMERIC_SNAPSHOT_SIGNALS = frozenset(
    (
        "simulator.time_s",
        "attitude.pitch_deg",
        "attitude.roll_deg",
        "navigation.heading_deg",
        "navigation.track_true_deg",
        "navigation.heading_true_deg",
        "altitude.agl_ft",
        "altitude.msl_ft",
        "position.latitude_deg",
        "position.longitude_deg",
        "airspeed.indicated_kt",
        "airspeed.true_kt",
        "vertical_speed.fpm",
        "ground.speed_mps",
        "velocity.local_x_mps",
        "velocity.local_z_mps",
        "rates.pitch_deg_s",
        "rates.roll_deg_s",
        "rates.yaw_deg_s",
        "aero.sideslip_deg",
        "engine.throttle_ratio",
        "wing.flap_ratio",
        "controls.elevator_trim_ratio",
        "ast.wind_speed_kt",
        "ast.wind_heading_deg_mag",
        *(f"hitl.reference_{axis}_deg" for axis in ANGULAR_AXES),
    )
)


class HitlHardwareMetadata(SPMContract):
    participant_code: ParticipantCode
    session_stage: Stage
    stick_device: str = Field(default="Thrustmaster HOTAS Warthog Joystick", min_length=1)
    throttle_device: str = Field(default="Thrustmaster HOTAS Warthog Throttle", min_length=1)
    rudder_device: str = Field(default="Thrustmaster TPR Rudder", min_length=1)
    eye_tracker_enabled: bool = True
    physio_sensor_enabled: bool = True
    axis_deadzones: dict[Inceptor, Ratio]
    linear_response_curve_verified: bool


class HitlFlightFrame(SPMContract):
    monotonic_time_s: Nonnegative
    simulator_time_s: Nonnegative
    snapshot: AircraftStateSnapshot
    human_pitch: SignedRatio
    human_roll: SignedRatio
    human_yaw: SignedRatio
    human_throttle: Ratio
    human_trim: SignedRatio
    human_flaps: Ratio

    @field_validator("snapshot", mode="before")
    @classmethod
    def reject_coerced_clock_types(cls, value: object) -> object:
        if isinstance(value, Mapping):
            for field in ("simulator_time_s", "sequence", "request_sequence"):
                if (item := value.get(field)) is not None:
                    finite_number(item, field)
                    if field != "simulator_time_s" and type(item) is not int:
                        raise ValueError(f"{field} must be an integer")
        return value

    @model_validator(mode="after")
    def aligned_snapshot(self) -> HitlFlightFrame:
        snapshot_time = self.snapshot.simulator_time_s
        if snapshot_time is not None and not math.isclose(
            snapshot_time,
            self.simulator_time_s,
            rel_tol=0,
            abs_tol=1e-5,
        ):
            raise ValueError("Frame and snapshot simulator times disagree")
        for key in NUMERIC_SNAPSHOT_SIGNALS.intersection(self.snapshot.signals):
            finite_number(self.snapshot.signals[key], key)
        signal_time = self.snapshot.signals.get("simulator.time_s")
        if signal_time is not None and not math.isclose(
            finite_number(signal_time, "simulator.time_s"),
            self.simulator_time_s,
            rel_tol=0,
            abs_tol=1e-5,
        ):
            raise ValueError("Frame and semantic simulator times disagree")
        return self


class GazeFixationSample(SPMContract):
    monotonic_time_s: Nonnegative
    aoi: AOI
    dwell_duration_s: Nonnegative | None = None
    confidence: Ratio


class PhysioArousalSample(SPMContract):
    monotonic_time_s: Nonnegative
    heart_rate_bpm: Real | None = Field(default=None, gt=20, lt=240)
    rmssd_hrv_ms: Real | None = Field(default=None, ge=0, lt=500)
    respiration_rate_brpm: Real | None = Field(default=None, gt=2, lt=80)


def _planned_role(scenario_id: HitlScenarioId, repetition: int) -> Split:
    if repetition == 1 and scenario_id in (CALIBRATION, SCENARIOS[0]):
        return "identification_train"
    return "out_of_sample_test"


class HitlTrialRecord(SPMContract):
    trial_id: TrialId
    hardware: HitlHardwareMetadata
    scenario_id: HitlScenarioId
    split_role: Split
    repetition: int = Field(default=1, ge=1)
    severity: Severity | None = None
    flight_frames: tuple[HitlFlightFrame, ...] = Field(min_length=2)
    gaze_samples: tuple[GazeFixationSample, ...] = ()
    physio_samples: tuple[PhysioArousalSample, ...] = ()
    nasa_tlx_score: Real | None = Field(default=None, ge=0, le=100)

    @model_validator(mode="after")
    def validate_record(self) -> HitlTrialRecord:
        if (
            self.split_role == "identification_train"
            and _planned_role(
                self.scenario_id,
                self.repetition,
            )
            != self.split_role
        ):
            raise ValueError(LEAKAGE_ERROR)
        if self.severity is not None and self.scenario_id != SCENARIOS[-1]:
            raise ValueError("Weather severity is only defined for AST 2B")
        if (self.gaze_samples and not self.hardware.eye_tracker_enabled) or (
            self.physio_samples and not self.hardware.physio_sensor_enabled
        ):
            raise ValueError("A sensor stream is present for a disabled device")
        first = self.flight_frames[0].snapshot
        sim_gaps = []
        mono_gaps = []
        for previous, current in pairwise(self.flight_frames):
            sim_gap = current.simulator_time_s - previous.simulator_time_s
            mono_gap = current.monotonic_time_s - previous.monotonic_time_s
            if min(sim_gap, mono_gap) <= 0 or max(sim_gap, mono_gap) > 0.30:
                raise ValueError("Flight clocks must advance continuously with gaps at most 0.30 s")
            sim_gaps.append(sim_gap)
            mono_gaps.append(mono_gap)
            snapshot = current.snapshot
            if (
                snapshot.sequence <= previous.snapshot.sequence
                or snapshot.aircraft_id != first.aircraft_id
                or snapshot.aircraft_identity_token != first.aircraft_identity_token
                or snapshot.source != first.source
            ):
                raise ValueError(
                    "Flight snapshots must preserve aircraft identity and sequence order"
                )
        # Tolerate clock jitter and occasional dropped frames around the nominal rate.
        if any(not 0.019 <= np.median(gaps) <= 0.052 for gaps in (sim_gaps, mono_gaps)):
            raise ValueError("Expected nominal flight sampling at 20–50 Hz")
        sensor_streams: tuple[Sequence[GazeFixationSample | PhysioArousalSample], ...] = (
            self.gaze_samples,
            self.physio_samples,
        )
        for stream in sensor_streams:
            if any(b.monotonic_time_s < a.monotonic_time_s for a, b in pairwise(stream)):
                raise ValueError("Sensor samples must be timestamp ordered")
        return self


class SessionTrial(SPMContract):
    trial_id: TrialId
    scenario_id: HitlScenarioId
    session_stage: Stage
    split_role: Split
    repetition: int = Field(ge=1)


def build_counterbalanced_session_plan(
    participant_index: int,
    session_stage: Stage,
    seed: int,
    *,
    repetitions: int = 1,
) -> tuple[SessionTrial, ...]:
    """Seeded Williams square balances scenario position and first-order carryover."""
    if type(participant_index) is not int or not 0 <= participant_index < 999_999_999_999:
        raise ValueError("Participant index must be a nonnegative integer")
    if type(seed) is not int or seed < 0 or type(repetitions) is not int or repetitions < 1:
        raise ValueError("Seed and positive repetition count must be integers")
    if session_stage not in ("session1_novice", "session2_trained"):
        raise ValueError("Invalid session stage")
    rng = np.random.default_rng(seed)
    participant = f"P{participant_index + 1:02d}"
    stage_offset = 2 if session_stage == "session2_trained" else 0
    scenarios: list[tuple[HitlScenarioId, int]] = [(CALIBRATION, 1)]
    for repetition in range(1, repetitions + 1):
        order = rng.permutation(4)
        row = (participant_index + stage_offset) % 4
        scenarios.extend(
            (SCENARIOS[order[(index + row) % 4]], repetition) for index in (0, 1, 3, 2)
        )
    return tuple(
        SessionTrial(
            trial_id=f"{participant}-{session_stage}-{index:02d}",
            scenario_id=scenario,
            session_stage=session_stage,
            split_role=_planned_role(scenario, repetition),
            repetition=repetition,
        )
        for index, (scenario, repetition) in enumerate(scenarios, start=1)
    )


class ScanIntervalEstimate(SPMContract):
    median_s: Real = Field(gt=0)
    iqr_s: Nonnegative | None
    revisit_count: int = Field(ge=0)
    used_fallback: bool


def extract_empirical_scan_intervals(
    gaze_samples: Sequence[GazeFixationSample],
    *,
    minimum_confidence: float = 0.6,
    fallback_interval_s: float = 0.22,
) -> dict[ChannelName, ScanIntervalEstimate]:
    threshold = finite_number(minimum_confidence, "minimum confidence")
    fallback = finite_number(fallback_interval_s, "fallback interval")
    if not 0 <= threshold <= 1 or fallback <= 0:
        raise ValueError("Invalid gaze confidence threshold or fallback interval")
    return _summarize_scan_periods(_gaze_revisit_periods(gaze_samples, threshold), fallback)


def _gaze_revisit_periods(
    gaze_samples: Sequence[GazeFixationSample],
    threshold: float = 0.6,
) -> dict[AOI, list[float]]:
    starts: dict[AOI, list[float]] = {}
    previous_aoi = None
    fixation_end = -1.0
    for sample in sorted(gaze_samples, key=lambda sample: sample.monotonic_time_s):
        if sample.aoi == "blink_lost" or sample.confidence < threshold:
            continue
        start = sample.monotonic_time_s
        end = start + (sample.dwell_duration_s or 0.0)
        if sample.aoi != previous_aoi or start > fixation_end:
            starts.setdefault(sample.aoi, []).append(start)
            fixation_end = end
        else:
            fixation_end = max(fixation_end, end)
        previous_aoi = sample.aoi

    return {
        aoi: [end - start for start, end in pairwise(times) if end > start]
        for aoi, times in starts.items()
    }


def _summarize_scan_periods(
    periods: Mapping[AOI, Sequence[float]],
    fallback: float,
) -> dict[ChannelName, ScanIntervalEstimate]:
    result: dict[ChannelName, ScanIntervalEstimate] = {}
    for channel, aoi in AOI_FOR_CHANNEL.items():
        intervals = np.asarray(periods.get(aoi, ()), dtype=float)
        intervals = intervals[intervals > 0]
        result[channel] = ScanIntervalEstimate(
            median_s=float(np.median(intervals)) if intervals.size else fallback,
            iqr_s=float(np.percentile(intervals, 75) - np.percentile(intervals, 25))
            if intervals.size
            else None,
            revisit_count=int(intervals.size),
            used_fallback=not intervals.size,
        )
    return result


def load_hitl_trials(directory: Path) -> tuple[HitlTrialRecord, ...]:
    """Read JSON records/arrays and JSONL records. Paths are used only for reading."""
    if not directory.is_dir():
        raise ValueError(f"HITL input is not a directory: {directory}")
    trials: list[HitlTrialRecord] = []
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix.lower() not in (".json", ".jsonl"):
            continue
        try:
            content = path.read_text(encoding="utf-8-sig")
            if path.suffix.lower() == ".jsonl":
                for line_number, line in enumerate(content.splitlines(), 1):
                    if line.strip():
                        try:
                            trials.append(HitlTrialRecord.model_validate_json(line))
                        except ValidationError as error:
                            raise ValueError(
                                f"Invalid HITL record at line {line_number}: "
                                f"{error.error_count()} validation error(s)"
                            ) from None
            else:
                data = json.loads(content)
                for record in data if isinstance(data, list) else [data]:
                    trials.append(HitlTrialRecord.model_validate_json(json.dumps(record)))
        except (OSError, ValueError) as error:
            if isinstance(error, ValidationError):
                raise ValueError(
                    f"{path.name}: {error.error_count()} HITL validation error(s)"
                ) from None
            raise ValueError(f"{path.name}: {error}") from None
    if not trials:
        raise ValueError("No JSON or JSONL HITL trial records found")
    if len({trial.trial_id for trial in trials}) != len(trials):
        raise ValueError("Duplicate HITL trial identifiers")
    return tuple(trials)


class PilotParameterVector(SPMContract):
    tau0_s: Real = Field(ge=0.06, le=0.44)
    ke_pitch: Real = Field(ge=0.20, le=2.5)
    ke_roll: Real = Field(ge=0.20, le=2.5)
    ke_yaw: Real = Field(ge=0.20, le=2.5)
    alpha_m: Real = Field(ge=0.40, le=1.30)
    sigma_remnant: Real = Field(ge=0, le=0.50)

    @property
    def angular_gains(self) -> tuple[float, float, float]:
        return self.ke_pitch, self.ke_roll, self.ke_yaw


class IdentifiedPilotParameters(PilotParameterVector):
    participant_code: ParticipantCode
    session_stage: Stage
    scan_intervals: dict[ChannelName, ScanIntervalEstimate]
    train_trial_ids: tuple[TrialId, ...]
    calibration_trial_ids: tuple[TrialId, ...]
    scan_trial_ids: tuple[TrialId, ...]
    training_recording_hashes: tuple[str, ...]
    calibration_model_hash: str
    fit_rmse: Nonnegative
    residuals: dict[str, dict[str, tuple[Real, ...]]]
    alpha_profile_rmse_span: Nonnegative


def _recording_hash(trial: HitlTrialRecord) -> str:
    import hashlib

    # Exclude the trial label so an identical trace cannot re-enter with a new ID.
    payload = json.dumps(
        [frame.model_dump(mode="json") for frame in trial.flight_frames],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _train_scan_intervals(
    trials: Sequence[HitlTrialRecord],
) -> dict[ChannelName, ScanIntervalEstimate]:
    # Revisit intervals never span trial boundaries.
    per_trial = [_gaze_revisit_periods(_gaze_in_flight_window(trial)) for trial in trials]
    pooled = {
        aoi: [interval for intervals in per_trial for interval in intervals.get(aoi, ())]
        for aoi in set(AOI_FOR_CHANNEL.values())
    }
    return _summarize_scan_periods(pooled, fallback=0.22)


def _gaze_in_flight_window(trial: HitlTrialRecord) -> tuple[GazeFixationSample, ...]:
    start, end = trial.flight_frames[0].monotonic_time_s, trial.flight_frames[-1].monotonic_time_s
    return tuple(sample for sample in trial.gaze_samples if start <= sample.monotonic_time_s <= end)


def _scan_period_s(estimate: ScanIntervalEstimate) -> float:
    return max(0.06, min(1.20, estimate.median_s))


CAL_MAPPINGS = np.array([0.10, 0.04, 0.10])
CAL_CHANNEL = PerceptualChannelConfig(deadband=0.10)
CAL_STATE_SIGNALS = ("attitude.pitch_deg", "attitude.roll_deg", "navigation.heading_deg")


def _calibration_parameters(root: Path) -> HessParameters:
    # The scheduled identification maneuver isolates proportional tracking in the
    # linear range, keeping the Hess neuromuscular and local feedback dynamics.
    return benchmark_pitch_parameters(root).model_copy(
        update={
            "sigma_mode": "hard_switch",
            "sigma_threshold": 10.0,
            "kedot": 0.0,
            "delta_t2_s": 0.0,
            "perceptual_error_deadband_deg": 0.0,
            "error_rate_method": "low_pass_filtered_derivative",
            "error_rate_filter_cutoff_hz": 0.05,
            "max_pilot_output_n": 8.0,
        }
    )


def _angular_error(snapshot: AircraftStateSnapshot) -> tuple[float, float, float]:
    targets = [number(snapshot, f"hitl.reference_{axis}_deg") for axis in ANGULAR_AXES]
    current = [number(snapshot, signal) for signal in CAL_STATE_SIGNALS]
    return targets[0] - current[0], targets[1] - current[1], wrapped_degrees(targets[2], current[2])


@dataclass(frozen=True)
class _CalibrationWindow:
    trial_id: str
    dt: float
    held_errors: FloatArray
    refreshed: NDArray[np.bool_]
    extrapolation: FloatArray
    measured: FloatArray
    muscle: NeuromuscularModel


def _calibration_window(
    trial: HitlTrialRecord,
    scans: dict[ChannelName, ScanIntervalEstimate],
    base: HessParameters,
) -> _CalibrationWindow:
    frames = trial.flight_frames
    time = np.array([frame.simulator_time_s - frames[0].simulator_time_s for frame in frames])
    dt = float(np.median(np.diff(time)))
    if not 0.019 <= dt <= 0.052 or time[-1] < 4 or np.max(np.diff(time)) > 2 * dt:
        raise ValueError("Calibration requires a continuous 20–50 Hz trace of at least 4 seconds")
    grid = dt * np.arange(math.floor(time[-1] / dt + 1e-9) + 1)
    raw = np.array([_angular_error(frame.snapshot) for frame in frames])
    target = np.array([(frame.human_pitch, frame.human_roll, frame.human_yaw) for frame in frames])
    if np.any(np.ptp(raw, axis=0) < 0.5):
        raise ValueError("Calibration excitation must span at least 0.5 degrees on every axis")
    if np.any(np.abs(target) >= 0.98):
        raise ValueError("Calibration input reaches saturation; use a linear-range recording")
    errors = np.column_stack([np.interp(grid, time, column) for column in raw.T])
    measured = np.column_stack([np.interp(grid, time, column) for column in target.T])
    errors = np.sign(errors) * np.maximum(0, np.abs(errors) - CAL_CHANNEL.deadband)
    scan_ticks = np.array(
        [math.ceil(_scan_period_s(scans[channel]) / dt - 1e-9) for channel in ANGULAR_AXES]
    )
    ticks = np.arange(grid.size)[:, None]
    age = ticks % scan_ticks
    index = ticks - age
    return _CalibrationWindow(
        trial.trial_id,
        dt,
        errors[index, np.arange(3)],
        age == 0,
        CAL_CHANNEL.extrapolation_weight * np.exp(-age * dt / CAL_CHANNEL.extrapolation_decay_s),
        measured,
        NeuromuscularModel(
            dt,
            base.neuromuscular_frequency_rad_s,
            base.neuromuscular_damping,
        ),
    )


def _calibration_response(
    window: _CalibrationWindow,
    candidates: FloatArray,
    base: HessParameters,
) -> FloatArray:
    """Batch the exact discrete proportional Hess recurrence across trial parameters."""
    delays = np.rint(candidates[:, 0] / window.dt).astype(int)
    ke = candidates[:, 1:4]
    model_gain = candidates[:, 4:5] * base.k2_true * base.t2_true_s
    position = np.zeros_like(ke)
    velocity = position.copy()
    local_lp = position.copy()
    prediction_lp = position.copy()
    prediction_anchor = position.copy()
    feedback_alpha = -math.expm1(-window.dt / base.t1_s)
    prediction_alpha = -math.expm1(-window.dt / base.t2_true_s)
    a, b = window.muscle.a, window.muscle.b[:, 0]
    history = np.zeros((len(window.measured), len(candidates), 3))
    response = np.empty_like(history)
    candidate_index = np.arange(len(candidates))
    for t in range(len(history)):
        prediction = model_gain * prediction_lp
        prediction_anchor = np.where(window.refreshed[t], prediction, prediction_anchor)
        sensed = window.held_errors[t] - window.extrapolation[t] * (prediction - prediction_anchor)
        history[t] = sensed
        delayed = history[np.maximum(t - delays, 0), candidate_index] * (t >= delays)[:, None]
        feedback = position + prediction
        local_lp += feedback_alpha * (feedback - local_lp)
        force = base.yde_gain * ke * delayed - base.k1 * (feedback - local_lp)
        position, velocity = (
            a[0, 0] * position + a[0, 1] * velocity + b[0] * force,
            a[1, 0] * position + a[1, 1] * velocity + b[1] * force,
        )
        prediction_lp += prediction_alpha * (position - prediction_lp)
        response[t] = position * CAL_MAPPINGS
    return response


def _innovation(residual_force: FloatArray, dt: float, bandwidth: float) -> FloatArray:
    pole = math.exp(-2 * math.pi * bandwidth * dt)
    return (residual_force[1:] - pole * residual_force[:-1]) / math.sqrt(1 - pole**2)


def identify_participant_parameters(
    train_trials: Sequence[HitlTrialRecord],
    *,
    root: Path = ROOT,
) -> IdentifiedPilotParameters:
    # Check split and condition before consuming signals, gaze, configs or RNG.
    if any(
        trial.split_role != "identification_train"
        or _planned_role(trial.scenario_id, trial.repetition) != "identification_train"
        for trial in train_trials
    ):
        raise ValueError(LEAKAGE_ERROR)
    if not train_trials:
        raise ValueError("At least one identification training trial is required")
    hardware = train_trials[0].hardware
    if any(
        (trial.hardware.participant_code, trial.hardware.session_stage)
        != (hardware.participant_code, hardware.session_stage)
        for trial in train_trials
    ):
        raise ValueError("Identification requires one participant and session")
    ids = tuple(trial.trial_id for trial in train_trials)
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate training trial identifiers")
    calibration = tuple(trial for trial in train_trials if trial.scenario_id == CALIBRATION)
    if not calibration:
        raise ValueError(
            "Identification requires a CALIB_STEP_MULTISINE trial with reference signals"
        )
    if not all(trial.hardware.linear_response_curve_verified for trial in calibration):
        raise ValueError("Calibration requires verified linear joystick response")
    scans = _train_scan_intervals(train_trials)
    base = _calibration_parameters(root)
    windows = [_calibration_window(trial, scans, base) for trial in calibration]
    lower = np.array([0.06, 0.20, 0.20, 0.20, 0.40])
    upper = np.array([0.44, 2.50, 2.50, 2.50, 1.30])

    def loss(candidates: FloatArray) -> FloatArray:
        score = np.zeros(len(candidates))
        for window in windows:
            difference = (
                window.measured[:, None]
                - _calibration_response(
                    window,
                    candidates,
                    base,
                )
            ) / CAL_MAPPINGS
            innovations = _innovation(difference, window.dt, base.remnant_bandwidth_hz)
            score += np.sum(innovations**2, axis=(0, 2))
        return score

    # Variable projection initializes the gains for each delay, then coordinate
    # refinements jointly account for the gain-dependent blind-window feedback.
    dt = min(window.dt for window in windows)
    delays = np.unique(
        np.clip(np.r_[np.arange(lower[0], upper[0], dt), upper[0]], lower[0], upper[0])
    )
    grid = np.tile([0.18, 1.0, 1.0, 1.0, 0.85], (len(delays), 1))
    grid[:, 0] = delays
    cross = np.zeros((len(grid), 3))
    square = np.zeros_like(cross)
    for window in windows:
        response = _calibration_response(window, grid, base)
        cross += np.sum(response * window.measured[:, None], axis=0)
        square += np.sum(response**2, axis=0)
    if np.any(square.max(axis=0) < 1e-6):
        raise ValueError("Calibration references do not excite all three angular axes")
    grid[:, 1:4] = np.clip(cross / np.maximum(square, 1e-12), lower[1:4], upper[1:4])
    current = grid[np.argmin(loss(grid))]
    steps = np.array([dt, 0.04, 0.04, 0.04, 0.25])
    for reduction in (1.0, 0.5, 0.25, 0.125, 0.0625, 0.03125):
        offsets = np.eye(5) * steps * reduction
        for _ in range(6):
            candidates = np.clip(
                np.vstack([current, current + offsets, current - offsets]), lower, upper
            )
            best = int(np.argmin(loss(candidates)))
            if best == 0:
                break
            current = candidates[best]
    # Profile the remnant RMS from the least-squares innovations. This avoids
    # matching a human recording to an arbitrary seeded noise realization.
    residuals: dict[str, dict[str, tuple[float, ...]]] = {}
    strain = []
    innovations_all = []
    for window in windows:
        residual = window.measured - _calibration_response(window, current[None], base)[:, 0]
        residuals[window.trial_id] = {
            axis: tuple(map(float, residual[:, i])) for i, axis in enumerate(ANGULAR_AXES)
        }
        strain.append(residual.ravel())
        innovations_all.append(
            _innovation(residual / CAL_MAPPINGS, window.dt, base.remnant_bandwidth_hz).ravel()
        )
    tau, pitch, roll, yaw, alpha = map(float, current)
    residual_vector = np.concatenate(strain)
    innovations_vector = np.concatenate(innovations_all)
    sensitivity = np.tile(current, (3, 1))
    sensitivity[:, 4] = [lower[4], alpha, upper[4]]
    profile = np.sqrt(loss(sensitivity) / innovations_vector.size)
    return IdentifiedPilotParameters(
        participant_code=hardware.participant_code,
        session_stage=hardware.session_stage,
        tau0_s=tau,
        ke_pitch=pitch,
        ke_roll=roll,
        ke_yaw=yaw,
        alpha_m=alpha,
        sigma_remnant=min(0.50, float(np.sqrt(np.mean(innovations_vector**2)))),
        fit_rmse=float(np.sqrt(np.mean(residual_vector**2))),
        residuals=residuals,
        train_trial_ids=ids,
        calibration_trial_ids=tuple(trial.trial_id for trial in calibration),
        scan_trial_ids=tuple(
            trial.trial_id for trial in train_trials if _gaze_in_flight_window(trial)
        ),
        scan_intervals=scans,
        training_recording_hashes=tuple(map(_recording_hash, train_trials)),
        calibration_model_hash=base.configuration_hash,
        alpha_profile_rmse_span=float(np.ptp(profile)),
    )


class AxisAgreement(SPMContract):
    mae: Nonnegative
    rmse: Nonnegative
    dwell_wasserstein_s: Nonnegative
    psd_band_absolute_error: dict[str, Nonnegative]


class TrajectoryAgreement(SPMContract):
    compared_duration_s: Nonnegative
    cross_track_rmse_m: Nonnegative
    airspeed_rmse_kt: Nonnegative
    altitude_rmse_ft: Nonnegative


class ModelConsistency(SPMContract):
    axis_metrics: dict[str, AxisAgreement]
    mean_axis_mae: Nonnegative
    mean_axis_rmse: Nonnegative
    mean_dwell_wasserstein_s: Nonnegative
    throttle_step_difference: int
    shadow_control_metrics: AstTrialMetrics
    urgency: tuple[Ratio, ...]
    heart_rate_urgency_rho: SignedRatio | None
    respiration_urgency_rho: SignedRatio | None
    heart_rate_pairs: int = Field(ge=0)
    respiration_pairs: int = Field(ge=0)
    closed_loop_metrics: AstTrialMetrics | None
    closed_loop_fidelity: Literal["offline_coupled_6dof_presim"] | None
    closed_loop_elapsed_s: Nonnegative | None
    closed_loop_trajectory_agreement: TrajectoryAgreement | None


class HumanModelConsistency(SPMContract):
    trial_id: TrialId
    participant_code: ParticipantCode
    session_stage: Stage
    scenario_id: HitlScenarioId
    severity: Severity | None
    repetition: int = Field(ge=1)
    flight_sample_count: int = Field(ge=2)
    metric_dt_s: Real = Field(gt=0)
    identified_configuration_hash: str
    observed_metrics: AstTrialMetrics
    models: dict[EvaluatedModel, ModelConsistency]


class LongitudinalEvolution(SPMContract):
    participant_code: ParticipantCode
    delta_tau0_s: Real
    delta_alpha_m: Real
    delta_mean_scan_s: Real | None
    delta_heldout_mae: Real | None
    matched_heldout_conditions: int = Field(ge=0)


def _average_ranks(values: FloatArray) -> FloatArray:
    order = np.argsort(values, kind="stable")
    _, counts = np.unique(values[order], return_counts=True)
    ends = np.cumsum(counts)
    ranks = np.empty(len(values))
    ranks[order] = np.repeat(ends - (counts - 1) / 2, counts)
    return ranks


def spearman_rank_correlation(
    x: Sequence[float | None],
    y: Sequence[float | None],
) -> float | None:
    if len(x) != len(y):
        raise ValueError("Correlation sequences must be aligned and equal length")
    pairs = []
    for a, b in zip(x, y, strict=True):
        for value in (a, b):
            if value is not None and (
                isinstance(value, (bool, np.bool_))
                or not isinstance(value, (int, float, np.integer, np.floating))
                or not math.isfinite(value)
            ):
                raise ValueError("Correlation input must be finite or None")
        if a is not None and b is not None:
            pairs.append((a, b))
    if len(pairs) < 3:
        return None
    first, second = (_average_ranks(column) for column in np.asarray(pairs, dtype=float).T)
    first -= np.mean(first)
    second -= np.mean(second)
    denominator = float(np.linalg.norm(first) * np.linalg.norm(second))
    return clip(float(first @ second) / denominator, 1.0) if denominator else None


def _mission_config(root: Path) -> FullMissionConfig:
    return FullMissionConfig.load(root / "configs/flight_tests/cykf_rwy08_full_mission/1.0.0.yaml")


def _runway_position(snapshot: AircraftStateSnapshot) -> tuple[float, float]:
    return CYKF_26.to_runway_frame(
        number(snapshot, "position.latitude_deg"),
        number(snapshot, "position.longitude_deg"),
    )


def _scenario(root: Path, trial: HitlTrialRecord) -> AstBenchmarkScenario:
    return next(
        item
        for item in load_benchmark_scenarios(root)
        if item.scenario_id == trial.scenario_id
        and item.severity
        == ("go_around_boundary" if trial.severity == "go_around_boundary" else None)
    )


class _ReplayPilot:
    """Run the existing controllers with read-only aircraft snapshots."""

    def __init__(
        self,
        root: Path,
        mission: FullMissionConfig,
        scenario: AstBenchmarkScenario,
        stage: Stage,
        model: EvaluatedModel,
        parameters: PilotParameterVector,
        scans: dict[ChannelName, ScanIntervalEstimate],
        *,
        seed: int,
    ) -> None:
        self.mission = mission
        self.scenario = scenario
        self.model = model
        self.scans = scans
        self.rotation_started = False
        self.go_around = False
        self.pid = ClosedLoopMissionController(mission)
        self.pilot: FourAxisPilotController | None = None
        self.scheduler: TacticalModeAndAttentionScheduler | None = None
        if model == "M0_PID":
            return
        novice = stage == "session1_novice"
        config = _pilot_config(
            root,
            "M1_Vanilla_Hess"
            if model == "M1_Vanilla_Hess"
            else "M4_DM_4Axis_Novice"
            if novice
            else "M3_DM_4Axis_Skilled",
            seed,
        )

        def fitted(base: HessParameters, ke: float) -> HessParameters:
            return base.model_copy(
                update={
                    "tau0_s": parameters.tau0_s,
                    "ke": ke,
                    "alpha_m": parameters.alpha_m,
                    "remnant_rms_n": parameters.sigma_remnant,
                }
            )

        if model == "DM-4Axis-SPM":
            pitch, roll, yaw = parameters.angular_gains
            config = config.model_copy(
                update={
                    "pitch_parameters": fitted(config.pitch_parameters, pitch),
                    "roll_manifest": config.roll_manifest.model_copy(
                        update={"parameters": fitted(config.roll_manifest.parameters, roll)},
                    ),
                    "yaw_config": config.yaw_config.model_copy(
                        update={"parameters": fitted(config.yaw_config.parameters, yaw)},
                    ),
                }
            )
            scheduler_config = (
                TacticalSchedulerConfig.novice() if novice else TacticalSchedulerConfig.skilled()
            ).model_copy(
                update={
                    "go_around_gate_agl_ft": 350.0,
                    "instability_confirm_s": mission.targets.approach_instability_hold_s,
                    "max_approach_cross_track_m": 30.0,
                    "max_approach_sink_fpm": 500.0,
                    "max_approach_speed_error_kt": 8.0,
                }
            )
            self.scheduler = TacticalModeAndAttentionScheduler(scheduler_config, CYKF_26)
        self.pilot = FourAxisPilotController(config)

    def guidance(self, snapshot: AircraftStateSnapshot) -> MissionGuidance:
        along, cross = _runway_position(snapshot)
        height = number(snapshot, "altitude.agl_ft")
        ground = on_ground(snapshot)
        heading = CYKF_26.magnetic_heading_deg
        altitude = None
        speed = self.scenario.target_ias_kt
        runway_rad = math.radians(CYKF_26.true_heading_deg)
        leftward = -number(snapshot, "velocity.local_x_mps") * math.cos(runway_rad) - number(
            snapshot, "velocity.local_z_mps"
        ) * math.sin(runway_rad)
        if self.scenario.is_takeoff:
            assert self.scenario.rotation_speed_kt is not None
            ias = ast_control_ias(snapshot, ground_takeoff=ground)
            self.rotation_started |= ias >= self.scenario.rotation_speed_kt
            pitch = self.mission.targets.rotation_pitch_deg if self.rotation_started else 0.0
            throttle = 1.0
            if ground:
                phase = (
                    MissionPhaseState.ROTATE
                    if self.rotation_started
                    else MissionPhaseState.TAKEOFF_ROLL
                )
                speed = self.scenario.rotation_speed_kt
                track_error = (
                    wrapped_degrees(
                        CYKF_26.true_heading_deg, number(snapshot, "navigation.track_true_deg")
                    )
                    if number(snapshot, "ground.speed_mps") >= 5
                    else 0.0
                )
                heading += clip(0.65 * cross + 0.6 * track_error, 6) - 0.8 * number(
                    snapshot,
                    "rates.yaw_deg_s",
                )
                bank = clip(0.8 * self.scenario.active_wind.nominal_right_crosswind_kt, 5.0)
            else:
                phase = MissionPhaseState.ROTATE if height < 20 else MissionPhaseState.INITIAL_CLIMB
                bank = clip(math.degrees(math.atan2(0.10 * cross + 0.64 * leftward, G)), 12.0)
        elif self.go_around or snapshot.signals.get("hitl.mission_phase") == "GO_AROUND":
            phase = MissionPhaseState.GO_AROUND
            pitch, bank, speed, throttle = 7.5, 0.0, 75.0, 1.0
        else:
            phase = MissionPhaseState.APPROACH
            altitude = CYKF_26.elevation_ft + glide_agl_ft(along)
            throttle = self.scenario.initial_throttle
            vsi = number(snapshot, "vertical_speed.fpm")
            nominal_sink = -number(snapshot, "ground.speed_mps") * 60 * GLIDE_SLOPE / FT_TO_M
            target_sink = nominal_sink + clip(1.65 * (glide_agl_ft(along) - height), 240.0)
            pitch = clip(1.0 + 0.008 * (target_sink - vsi), 7.0)
            if height <= 28 and self.scenario.scenario_id != SCENARIOS[2]:
                phase = MissionPhaseState.FLARE
                pitch = clip(4.2 + 0.014 * (-100 - vsi), 9.5)
            target_left = clip(-0.10 * cross, 5.0)
            bank = clip(math.degrees(math.atan2(0.72 * (leftward - target_left), G)), 10.0)
        return MissionGuidance(
            phase=phase,
            target_heading_deg=heading % 360,
            target_airspeed_kt=speed,
            target_altitude_ft=altitude,
            target_pitch_deg=pitch,
            target_roll_deg=bank,
            target_throttle=throttle,
            source_rule_id=self.scenario.scenario_id,
        )

    def step(
        self,
        snapshot: AircraftStateSnapshot,
        dt: float,
    ) -> tuple[ControlOutput, TacticalScheduleDirective | None]:
        guidance = self.guidance(snapshot)
        if self.pilot is None:
            return self.pid.compute(
                guidance,
                snapshot,
                dt,
                pitch_reference_deg=guidance.target_pitch_deg,
            ), None
        crosswind = (
            self.scenario.active_wind.nominal_right_crosswind_kt if on_ground(snapshot) else 0.0
        )
        directive = None
        schedule: FourAxisScheduleOverride | TacticalScheduleDirective
        if self.scheduler is None:
            schedule = FourAxisScheduleOverride(crosswind_from_right_kt=crosswind)
        else:
            directive = self.scheduler.step(
                guidance,
                snapshot,
                dt,
                channel_uncertainties=self.pilot.channel_uncertainties,
                crosswind_from_right_kt=crosswind,
            )
            cfg = self.scheduler.config
            directive = directive.model_copy(
                update={
                    "scan_intervals_s": {
                        channel: max(
                            cfg.min_scan_s,
                            min(
                                cfg.max_scan_s,
                                value * _scan_period_s(self.scans[channel]) / cfg.base_scan_s,
                            ),
                        )
                        for channel, value in directive.scan_intervals_s.items()
                    }
                }
            )
            self.go_around |= directive.go_around_triggered
            schedule = directive
        output = self.pilot.step(
            guidance,
            snapshot,
            dt,
            schedule=schedule,
            lateral_intent=LateralIntent(mode="bank_hold", bank_deg=guidance.target_roll_deg),
        )
        if self.model == "M1_Vanilla_Hess" and guidance.phase == MissionPhaseState.APPROACH:
            error = guidance.target_airspeed_kt - number(snapshot, "airspeed.indicated_kt")
            throttle = max(
                0.0, min(1.0, guidance.target_throttle + self.pid.throttle.update(error, dt))
            )
            output = output.model_copy(update={"throttle": throttle})
        return output, directive


def _controls(output: ControlOutput) -> tuple[float, float, float, float]:
    return (
        finite_number(output.pitch, "pitch"),
        finite_number(output.roll, "roll"),
        finite_number(output.yaw, "yaw"),
        finite_number(output.throttle, "throttle"),
    )


def _flight_sample(
    snapshot: AircraftStateSnapshot,
    time_s: float,
    controls: tuple[float, float, float, float],
    scenario: AstBenchmarkScenario,
    directive: TacticalScheduleDirective | None = None,
) -> AstTrialSample:
    along, cross = _runway_position(snapshot)
    height = number(snapshot, "altitude.agl_ft")
    speed = ast_control_ias(snapshot, ground_takeoff=on_ground(snapshot) and scenario.is_takeoff)
    pitch, roll, yaw, throttle = controls
    go_around = snapshot.signals.get("hitl.mission_phase") == "GO_AROUND" or (
        directive is not None and directive.mode == TacticalControlMode.PROACTIVE_GO_AROUND
    )
    return AstTrialSample(
        time_s=time_s,
        along_m=along,
        cross_m=cross,
        agl_ft=height,
        ias_kt=speed,
        target_ias_kt=75.0 if go_around else scenario.target_ias_kt,
        altitude_error_ft=None
        if scenario.is_takeoff or go_around
        else height - glide_agl_ft(along),
        vertical_speed_fpm=number(snapshot, "vertical_speed.fpm"),
        sideslip_deg=number(snapshot, "aero.sideslip_deg"),
        bank_deg=number(snapshot, "attitude.roll_deg"),
        pitch_attitude_deg=number(snapshot, "attitude.pitch_deg"),
        heading_relative_deg=wrapped_degrees(
            number(snapshot, "navigation.heading_deg"),
            CYKF_26.magnetic_heading_deg,
        ),
        on_ground=on_ground(snapshot),
        pitch=pitch,
        roll=roll,
        yaw=yaw,
        throttle=throttle,
        throttle_step=0.0,
        trim_step=0.0,
        tactical_mode=None if directive is None else directive.mode,
        tactical_reason=None if directive is None else directive.reason,
        go_around_triggered=(
            snapshot.signals.get("hitl.go_around_triggered") is True
            if directive is None
            else directive.go_around_triggered
        ),
    )


def _throttle_events(signal: FloatArray, dt: float) -> dict[int, float]:
    # Count directional lever excursions, including a rate-limited pulse as one event.
    velocity = np.diff(signal) / dt
    movement = np.where(np.abs(velocity) >= 0.002, np.sign(velocity), 0.0)
    boundaries = np.r_[0, np.flatnonzero(np.diff(movement)) + 1, len(movement)]
    return {
        int(end): float(signal[end] - signal[start])
        for start, end in pairwise(boundaries)
        if abs(signal[end] - signal[start]) >= 0.015
    }


def _uniform_samples(
    samples: Sequence[AstTrialSample],
    time: FloatArray,
) -> tuple[tuple[AstTrialSample, ...], float]:
    dt = float(np.median(np.diff(time)))
    grid = time[0] + dt * np.arange(math.floor((time[-1] - time[0]) / dt + 1e-9) + 1)
    data = np.array([[getattr(sample, axis) for axis in AXES] for sample in samples])
    interpolated = {axis: np.interp(grid, time, data[:, i]) for i, axis in enumerate(AXES)}
    neighbors = np.minimum(np.searchsorted(time, grid), len(time) - 1)
    neighbors = np.where(
        (neighbors > 0) & (grid - time[np.maximum(0, neighbors - 1)] < time[neighbors] - grid),
        neighbors - 1,
        neighbors,
    )
    steps = _throttle_events(interpolated["throttle"], dt)
    return tuple(
        samples[index].model_copy(
            update={
                **{axis: float(interpolated[axis][i]) for axis in AXES},
                "time_s": float(t),
                "throttle_step": steps.get(i, 0.0),
            }
        )
        for i, (t, index) in enumerate(zip(grid, neighbors, strict=True))
    ), dt


def _observed_metrics(
    samples: Sequence[AstTrialSample],
    time: FloatArray,
) -> tuple[AstTrialMetrics, float]:
    pair = next(
        (
            (previous, current)
            for previous, current in pairwise(samples)
            if not previous.on_ground and current.on_ground
        ),
        None,
    )
    touchdown = None if pair is None else (pair[1].along_m, max(0.0, -pair[0].vertical_speed_fpm))
    uniform, dt = _uniform_samples(samples, time)
    metrics = compute_trial_metrics(
        uniform,
        dt_s=dt,
        terminal_state=samples[-1],
        outcome="time_limit"
        if touchdown is None
        else (
            "landed"
            if 0 <= touchdown[0] <= 650 and abs(samples[-1].cross_m) <= 12 and touchdown[1] < 400
            else "unqualified_touchdown"
        ),
        touchdown=touchdown,
    )
    # Keep original event timing when a one-frame flag falls between grid samples.
    trigger = next((sample.agl_ft for sample in samples if sample.go_around_triggered), None)
    return metrics.model_copy(
        update={
            "go_around_triggered": trigger is not None,
            "go_around_trigger_agl_ft": trigger,
        }
    ), dt


def _physio_correlations(
    samples: Sequence[PhysioArousalSample],
    time: FloatArray,
    urgency: tuple[float, ...],
) -> tuple[float | None, float | None, int, int]:
    if not urgency:
        return None, None, 0, 0
    aligned = [sample for sample in samples if time[0] <= sample.monotonic_time_s <= time[-1]]
    values = np.interp([sample.monotonic_time_s for sample in aligned], time, urgency).tolist()
    heart = [sample.heart_rate_bpm for sample in aligned]
    breathing = [sample.respiration_rate_brpm for sample in aligned]
    return (
        spearman_rank_correlation(values, heart),
        spearman_rank_correlation(values, breathing),
        sum(value is not None for value in heart),
        sum(value is not None for value in breathing),
    )


def _control_agreement(
    measured: Sequence[AstTrialSample],
    predicted: Sequence[AstTrialSample],
    human: AstTrialMetrics,
    shadow: AstTrialMetrics,
) -> dict[str, AxisAgreement]:
    result = {}
    for axis in AXES:
        error = np.array(
            [
                getattr(actual, axis) - getattr(model, axis)
                for actual, model in zip(measured, predicted, strict=True)
            ]
        )
        # A zero-duration atom represents an absent dwell distribution.
        human_dwells = human.control_dwell_durations_s[axis] or (0.0,)
        model_dwells = shadow.control_dwell_durations_s[axis] or (0.0,)
        result[axis] = AxisAgreement(
            mae=float(np.mean(np.abs(error))),
            rmse=float(np.sqrt(np.mean(error**2))),
            dwell_wasserstein_s=wasserstein_1d(human_dwells, model_dwells),
            psd_band_absolute_error={
                band: abs(power - shadow.control_psd_band_power[axis][band])
                for band, power in human.control_psd_band_power[axis].items()
            },
        )
    return result


def _advance_plant(
    plant: CoupledC172PreSimPlant,
    output: ControlOutput,
    directive: TacticalScheduleDirective | None,
) -> AircraftStateSnapshot:
    detail = output.metadata.get("dm_4axis_spm", {})
    trim = float(detail.get("energy", {}).get("recommended_trim_delta_ratio", 0.0))
    return plant.step(
        output,
        trim_delta=trim,
        flap_ratio=None if directive is None else directive.recommended_flap_ratio,
    )


def _closed_loop_metrics(
    root: Path,
    mission: FullMissionConfig,
    scenario: AstBenchmarkScenario,
    stage: Stage,
    model: EvaluatedModel,
    parameters: IdentifiedPilotParameters,
    observed: Sequence[AstTrialSample],
    seed: int,
) -> tuple[AstTrialMetrics, float, TrajectoryAgreement]:
    dt = 0.02
    pilot = _ReplayPilot(
        root, mission, scenario, stage, model, parameters, parameters.scan_intervals, seed=seed
    )
    plant = CoupledC172PreSimPlant(scenario, seed=seed, dt_s=dt, runway=CYKF_26)
    samples: list[AstTrialSample] = []
    snapshot = plant.snapshot()
    previous_controls = (0.0, 0.0, 0.0, scenario.initial_throttle)
    outcome: Literal[
        "time_limit",
        "controller_envelope_exceeded",
        "landed",
        "unqualified_touchdown",
        "runway_excursion",
    ] = "time_limit"
    for _ in range(max(1, math.ceil(observed[-1].time_s / dt - 1e-10))):
        try:
            output, directive = pilot.step(snapshot, dt)
        except ValueError as error:
            if "envelope exceeded" not in str(error).lower() or not samples:
                raise
            outcome = "controller_envelope_exceeded"
            break
        previous_controls = _controls(output)
        samples.append(
            _flight_sample(snapshot, plant.time_s, previous_controls, scenario, directive)
        )
        snapshot = _advance_plant(plant, output, directive)
        if plant.touchdown is not None:
            along, sink = plant.touchdown
            outcome = (
                "landed"
                if (
                    not scenario.is_takeoff
                    and not pilot.go_around
                    and 0 <= along <= 650
                    and abs(plant.cross_m) <= 12
                    and sink < 400
                )
                else "unqualified_touchdown"
            )
            break
        if (
            scenario.is_takeoff
            and plant.on_ground
            and (abs(plant.cross_m) > CYKF_26.width_m / 2 or plant.along_m > CYKF_26.length_m)
        ):
            outcome = "runway_excursion"
            break
    terminal = _flight_sample(snapshot, plant.time_s, previous_controls, scenario)
    if pilot.go_around:
        terminal = terminal.model_copy(update={"altitude_error_ft": None, "target_ias_kt": 75.0})
    uniform, _ = (
        _uniform_samples(samples, np.array([sample.time_s for sample in samples]))
        if (len(samples) > 1)
        else (tuple(samples), dt)
    )
    metrics = compute_trial_metrics(
        uniform,
        dt_s=dt,
        terminal_state=terminal,
        outcome=outcome,
        touchdown=plant.touchdown,
    )
    return metrics, plant.time_s, _compare_trajectories(observed, (*samples, terminal))


def _compare_trajectories(
    observed: Sequence[AstTrialSample],
    simulated: Sequence[AstTrialSample],
) -> TrajectoryAgreement:
    model_time = [sample.time_s for sample in simulated]
    shared = [sample for sample in observed if sample.time_s <= model_time[-1] + 1e-10]
    time = np.array([sample.time_s for sample in shared])
    errors = []
    for attribute in ("cross_m", "ias_kt", "agl_ft"):
        values = np.interp(time, model_time, [getattr(sample, attribute) for sample in simulated])
        error = values - np.array([getattr(sample, attribute) for sample in shared])
        errors.append(float(np.sqrt(np.mean(error**2))))
    return TrajectoryAgreement(
        compared_duration_s=float(time[-1] - time[0]),
        cross_track_rmse_m=errors[0],
        airspeed_rmse_kt=errors[1],
        altitude_rmse_ft=errors[2],
    )


def evaluate_human_model_consistency(
    root: Path,
    trial: HitlTrialRecord,
    parameters: IdentifiedPilotParameters,
    *,
    seed: int = 6012,
    include_closed_loop: bool = True,
) -> HumanModelConsistency:
    if trial.split_role != "out_of_sample_test" or trial.scenario_id == CALIBRATION:
        raise ValueError("Consistency evaluation requires an out-of-sample benchmark flight")
    if (trial.hardware.participant_code, trial.hardware.session_stage) != (
        parameters.participant_code,
        parameters.session_stage,
    ):
        raise ValueError("Use parameters from the same participant and session")
    if trial.trial_id in parameters.train_trial_ids or _recording_hash(trial) in (
        parameters.training_recording_hashes
    ):
        raise ValueError("Held-out record duplicates a training record")
    if type(seed) is not int or seed < 0:
        raise ValueError("Seed must be a nonnegative integer")

    mission, scenario = _mission_config(root), _scenario(root, trial)
    frames = trial.flight_frames
    time = np.array([frame.monotonic_time_s for frame in frames])
    sim_time = np.array([frame.simulator_time_s for frame in frames])
    steps = np.r_[np.diff(sim_time)[0], np.diff(sim_time)]
    observed = [
        _flight_sample(
            frame.snapshot,
            float(frame.monotonic_time_s - time[0]),
            (frame.human_pitch, frame.human_roll, frame.human_yaw, frame.human_throttle),
            scenario,
        )
        for frame in frames
    ]
    human, metric_dt = _observed_metrics(observed, time)
    models: dict[EvaluatedModel, ModelConsistency] = {}
    for model in MODELS:
        pilot = _ReplayPilot(
            root,
            mission,
            scenario,
            trial.hardware.session_stage,
            model,
            parameters,
            parameters.scan_intervals,
            seed=seed,
        )
        predicted = []
        urgency = []
        for actual, frame, dt in zip(observed, frames, steps, strict=True):
            snapshot = frame.snapshot
            if snapshot.simulator_time_s is None:
                snapshot = snapshot.model_copy(update={"simulator_time_s": frame.simulator_time_s})
            output, directive = pilot.step(snapshot, float(dt))
            controls = _controls(output)
            predicted.append(
                actual.model_copy(
                    update={
                        **dict(zip(AXES, controls, strict=True)),
                        "tactical_mode": directive.mode if directive else None,
                        "tactical_reason": directive.reason if directive else None,
                        "go_around_triggered": directive.go_around_triggered
                        if directive
                        else False,
                    }
                )
            )
            if directive is not None:
                urgency.append(directive.urgency)
        shadow, _ = _observed_metrics(predicted, time)
        agreement = _control_agreement(observed, predicted, human, shadow)
        hr, rr, n_hr, n_rr = _physio_correlations(trial.physio_samples, time, tuple(urgency))
        closed, elapsed, trajectory = (
            _closed_loop_metrics(
                root,
                mission,
                scenario,
                trial.hardware.session_stage,
                model,
                parameters,
                observed,
                seed,
            )
            if include_closed_loop
            else (None, None, None)
        )
        models[model] = ModelConsistency(
            axis_metrics=agreement,
            mean_axis_mae=math.fsum(row.mae for row in agreement.values()) / len(AXES),
            mean_axis_rmse=math.fsum(row.rmse for row in agreement.values()) / len(AXES),
            mean_dwell_wasserstein_s=math.fsum(
                row.dwell_wasserstein_s for row in agreement.values()
            )
            / len(AXES),
            throttle_step_difference=shadow.throttle_discrete_step_count
            - human.throttle_discrete_step_count,
            shadow_control_metrics=shadow,
            urgency=tuple(urgency),
            heart_rate_urgency_rho=hr,
            respiration_urgency_rho=rr,
            heart_rate_pairs=n_hr,
            respiration_pairs=n_rr,
            closed_loop_metrics=closed,
            closed_loop_fidelity=FIDELITY if closed else None,
            closed_loop_elapsed_s=elapsed,
            closed_loop_trajectory_agreement=trajectory,
        )
    return HumanModelConsistency(
        trial_id=trial.trial_id,
        participant_code=trial.hardware.participant_code,
        session_stage=trial.hardware.session_stage,
        scenario_id=trial.scenario_id,
        repetition=trial.repetition,
        severity=trial.severity or ("recoverable" if trial.scenario_id == SCENARIOS[-1] else None),
        flight_sample_count=len(frames),
        metric_dt_s=metric_dt,
        identified_configuration_hash=parameters.configuration_hash,
        observed_metrics=human,
        models=models,
    )


def summarize_longitudinal_evolution(
    fits: Sequence[IdentifiedPilotParameters],
    predictions: Sequence[HumanModelConsistency],
) -> tuple[LongitudinalEvolution, ...]:
    by_session = {(fit.participant_code, fit.session_stage): fit for fit in fits}
    if len(by_session) != len(fits):
        raise ValueError("Duplicate participant/session fit")
    by_trial: dict[tuple[str, Stage], dict[tuple[HitlScenarioId, Severity | None, int], float]] = {}
    for result in predictions:
        session = (result.participant_code, result.session_stage)
        fit = by_session.get(session)
        if fit is None or fit.configuration_hash != result.identified_configuration_hash:
            raise ValueError("Held-out result has no matching fitted configuration")
        key = (result.scenario_id, result.severity, result.repetition)
        trials = by_trial.setdefault(session, {})
        if key in trials:
            raise ValueError("Duplicate held-out scenario, severity and repetition")
        trials[key] = result.models["DM-4Axis-SPM"].mean_axis_mae
    results = []
    for participant in sorted({fit.participant_code for fit in fits}):
        novice = by_session.get((participant, "session1_novice"))
        trained = by_session.get((participant, "session2_trained"))
        if novice is None or trained is None:
            continue
        before = by_trial.get((participant, "session1_novice"), {})
        after = by_trial.get((participant, "session2_trained"), {})
        common = before.keys() & after.keys()
        comparable = [
            channel
            for channel in CHANNELS
            if not (
                trained.scan_intervals[channel].used_fallback
                or novice.scan_intervals[channel].used_fallback
            )
        ]
        results.append(
            LongitudinalEvolution(
                participant_code=participant,
                delta_tau0_s=trained.tau0_s - novice.tau0_s,
                delta_alpha_m=trained.alpha_m - novice.alpha_m,
                delta_mean_scan_s=(
                    math.fsum(
                        trained.scan_intervals[channel].median_s
                        - novice.scan_intervals[channel].median_s
                        for channel in comparable
                    )
                    / len(comparable)
                    if comparable
                    else None
                ),
                delta_heldout_mae=(
                    math.fsum(after[key] - before[key] for key in common) / len(common)
                    if common
                    else None
                ),
                matched_heldout_conditions=len(common),
            )
        )
    return tuple(results)


class SyntheticSession(SPMContract):
    truth: PilotParameterVector
    session_plan: tuple[SessionTrial, ...]
    trials: tuple[HitlTrialRecord, ...]


def _synthetic_gaze(duration: float, interval: float) -> tuple[GazeFixationSample, ...]:
    targets: tuple[AOI, ...] = (
        "attitude_indicator",
        "heading_indicator",
        "airspeed_indicator",
        "windshield_runway",
    )
    return tuple(
        GazeFixationSample(
            monotonic_time_s=index * interval / len(targets),
            aoi=targets[index % len(targets)],
            dwell_duration_s=0.75 * interval / len(targets),
            confidence=0.96,
        )
        for index in range(math.floor(duration * len(targets) / interval) + 1)
    )


def _synthetic_calibration(
    root: Path,
    scenario: AstBenchmarkScenario,
    truth: PilotParameterVector,
    interval: float,
    seed: int,
    dt: float,
) -> tuple[HitlFlightFrame, ...]:
    plant = CoupledC172PreSimPlant(scenario, seed=seed, dt_s=dt)
    initial = plant.snapshot()
    channels = {
        channel: CAL_CHANNEL.model_copy(update={"base_scan_interval_s": interval})
        for channel in CHANNELS
    }
    gate = AsynchronousPerceptualGate(PerceptualGateConfig(channels=channels))
    base = _calibration_parameters(root)
    cores = [
        HessPilotCore(
            base.model_copy(
                update={
                    "tau0_s": truth.tau0_s,
                    "ke": ke,
                    "alpha_m": truth.alpha_m,
                    "remnant_rms_n": truth.sigma_remnant,
                    "remnant_seed": seed + index,
                }
            )
        )
        for index, ke in enumerate(truth.angular_gains)
    ]
    duration = 26.0
    rng = np.random.default_rng(seed)
    phases = rng.uniform(0, 2 * np.pi, size=(3, 3))
    t = dt * np.arange(round(duration / dt) + 1)
    angular = (
        np.sin(2 * np.pi * t[:, None, None] * np.array([0.35, 0.81, 1.63]) + phases)
        * np.array([1.05, 0.72, 0.65])
    ).sum(axis=2)
    angular += 0.9 * np.sign(np.sin(2 * np.pi * t[:, None] / np.array([4.5, 5.6, 3.7])))
    reference_zero = [number(initial, key) for key in CAL_STATE_SIGNALS]
    rows = []
    for index, timestamp in enumerate(t):
        values = [float(value) for value in angular[index]]
        timestamp = float(timestamp)
        raw: dict[ChannelName, float] = {"airspeed": 0.0}
        raw.update(zip(ANGULAR_AXES, values, strict=True))
        predictions: dict[ChannelName, float] = {"airspeed": 0.0}
        predictions.update(
            zip(ANGULAR_AXES, (core.last_internal_model_output for core in cores), strict=True)
        )
        perceived = gate.step(raw, predictions, dt)
        stick = [
            float(mapping * core.step(perceived[axis].perceived_error, dt).total_pilot_output_n)
            for axis, core, mapping in zip(ANGULAR_AXES, cores, CAL_MAPPINGS, strict=True)
        ]
        targets = {
            f"hitl.reference_{axis}_deg": zero + value
            for axis, zero, value in zip(ANGULAR_AXES, reference_zero, values, strict=True)
        }
        snapshot = initial.model_copy(
            update={
                "sequence": index,
                "simulator_time_s": timestamp,
                "signals": {**initial.signals, **targets, "simulator.time_s": timestamp},
            }
        )
        rows.append(
            HitlFlightFrame(
                monotonic_time_s=timestamp,
                simulator_time_s=timestamp,
                snapshot=snapshot,
                human_pitch=stick[0],
                human_roll=stick[1],
                human_yaw=stick[2],
                human_throttle=scenario.initial_throttle,
                human_trim=0.0,
                human_flaps=scenario.flap_ratio,
            )
        )
    return tuple(rows)


def _synthetic_flight(
    root: Path,
    mission: FullMissionConfig,
    scenario: AstBenchmarkScenario,
    stage: Stage,
    truth: PilotParameterVector,
    interval: float,
    seed: int,
    dt: float,
) -> tuple[tuple[HitlFlightFrame, ...], tuple[PhysioArousalSample, ...]]:
    scans = dict.fromkeys(
        CHANNELS,
        ScanIntervalEstimate(
            median_s=interval,
            iqr_s=0.0,
            revisit_count=12,
            used_fallback=False,
        ),
    )
    pilot = _ReplayPilot(root, mission, scenario, stage, "DM-4Axis-SPM", truth, scans, seed=seed)
    plant = CoupledC172PreSimPlant(scenario, seed=seed, dt_s=dt)
    snapshot = plant.snapshot()
    rng = np.random.default_rng(seed)
    rows = []
    physiology = []
    duration = 17 if scenario.is_takeoff else 22
    for index in range(round(duration / dt) + 1):
        output, directive = pilot.step(snapshot, dt)
        assert directive is not None
        pitch, roll, yaw, throttle = _controls(output)
        rows.append(
            HitlFlightFrame(
                monotonic_time_s=plant.time_s,
                simulator_time_s=plant.time_s,
                snapshot=snapshot,
                human_pitch=pitch,
                human_roll=roll,
                human_yaw=yaw,
                human_throttle=throttle,
                human_trim=plant.trim,
                human_flaps=plant.flaps,
            )
        )
        if index % 25 == 0:
            frequency = 15.0 + 6 * directive.urgency + float(rng.normal(0, 0.1))
            physiology.append(
                PhysioArousalSample(
                    monotonic_time_s=plant.time_s,
                    heart_rate_bpm=(
                        None
                        if index % 125 == 0
                        else 65.0 + 34 * directive.urgency + rng.normal(0, 0.5)
                    ),
                    rmssd_hrv_ms=None if index % 150 == 0 else 32.0,
                    respiration_rate_brpm=(
                        15.0 if scenario.scenario_id == SCENARIOS[2] else frequency
                    ),
                )
            )
        snapshot = _advance_plant(plant, output, directive)
    return tuple(rows), tuple(physiology)


def build_synthetic_session(
    root: Path,
    stage: Stage,
    *,
    seed: int,
    participant_index: int = 0,
) -> SyntheticSession:
    plan = build_counterbalanced_session_plan(participant_index, stage, seed)
    novice = stage == "session1_novice"
    truth = PilotParameterVector(
        tau0_s=0.22 if novice else 0.14,
        ke_pitch=0.98 if novice else 1.13,
        ke_roll=0.56 if novice else 0.66,
        ke_yaw=0.94 if novice else 1.06,
        alpha_m=0.73 if novice else 0.99,
        sigma_remnant=0.014 if novice else 0.004,
    )
    interval = 0.44 if novice else 0.22
    hardware = HitlHardwareMetadata(
        participant_code=f"P{participant_index + 1:02d}",
        session_stage=stage,
        axis_deadzones={"pitch": 0.0, "roll": 0.0, "yaw": 0.0, "throttle": 0.0},
        linear_response_curve_verified=True,
    )
    mission = _mission_config(root)
    scenarios = {
        row.scenario_id: row for row in load_benchmark_scenarios(root) if row.severity is None
    }
    rng = np.random.default_rng(np.random.SeedSequence([seed, participant_index, int(novice)]))
    trials = []
    dt = 0.02
    for scheduled in plan:
        trial_seed = int(rng.integers(1, 2**30))
        if scheduled.scenario_id == CALIBRATION:
            frames = _synthetic_calibration(
                root,
                scenarios[SCENARIOS[2]],
                truth,
                interval,
                trial_seed,
                dt,
            )
            physio: tuple[PhysioArousalSample, ...] = ()
        else:
            frames, physio = _synthetic_flight(
                root,
                mission,
                scenarios[scheduled.scenario_id],
                stage,
                truth,
                interval,
                trial_seed,
                dt,
            )
        gaze = _synthetic_gaze(frames[-1].monotonic_time_s, interval)
        trials.append(
            HitlTrialRecord(
                trial_id=scheduled.trial_id,
                hardware=hardware,
                scenario_id=scheduled.scenario_id,
                split_role=scheduled.split_role,
                repetition=scheduled.repetition,
                flight_frames=frames,
                gaze_samples=gaze,
                physio_samples=physio,
                nasa_tlx_score=65.0 if novice else 42.0,
            )
        )
    return SyntheticSession(truth=truth, session_plan=plan, trials=tuple(trials))
