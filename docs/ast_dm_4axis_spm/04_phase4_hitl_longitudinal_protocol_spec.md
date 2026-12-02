# Phase 4 Specification: Multimodal Longitudinal HITL Data Contract & Parameter Identification Pipeline

## 1. Phase Goal & Scope

Prepare the clean, offline-testable data contracts, randomized session generator, and leak-free parameter identification + human-similarity evaluator in `src/digital_pilot/hitl_protocol.py` (plus CLI `scripts/evaluate_hitl_similarity.py`) for the laboratory's longitudinal student experiments (**Session 1: Novice** vs. **Session 2: Post-Training Skilled** on X-Plane 11 + Thrustmaster HOTAS Warthog + TPR Rudder + Desktop Eye Tracker + Heart Rate / Respiration).

**Safety Rule**: Phase 4 modules process read-only HITL recordings and generate deterministic session manifests; they NEVER perform simulator writes!

---

## 2. Multimodal Recording Schema (`src/digital_pilot/hitl_protocol.py`)

### 2.1 Hardware & Biometric Schemas

1. **`HitlHardwareMetadata(FrozenModel)`**:
   - `participant_code: str` (anonymized ID, e.g. `"P01"` — no PII!)
   - `session_stage: Literal["session1_novice", "session2_trained"]`
   - `stick_device: str = "Thrustmaster HOTAS Warthog Joystick"`
   - `throttle_device: str = "Thrustmaster HOTAS Warthog Throttle"`
   - `rudder_device: str = "Thrustmaster TPR Rudder"`
   - `eye_tracker_enabled: bool = True`
   - `physio_sensor_enabled: bool = True`
   - `axis_deadzones: dict[str, float]`
   - `linear_response_curve_verified: bool`

2. **`GazeFixationSample(FrozenModel)`**:
   - `monotonic_time_s: float`
   - `aoi: Literal["airspeed_indicator", "attitude_indicator", "heading_indicator", "windshield_runway", "throttle_trim_quadrant", "other", "blink_lost"]`
   - `dwell_duration_s: float | None = Field(default=None, ge=0.0)`
   - `confidence: float = Field(ge=0.0, le=1.0)`

3. **`PhysioArousalSample(FrozenModel)`**:
   - `monotonic_time_s: float`
   - `heart_rate_bpm: float | None = Field(default=None, gt=20.0, lt=240.0)`
   - `rmssd_hrv_ms: float | None = Field(default=None, ge=0.0, lt=500.0)`
   - `respiration_rate_brpm: float | None = Field(default=None, gt=2.0, lt=80.0)`

4. **`HitlTrialRecord(FrozenModel)`**:
   - `trial_id: str`
   - `hardware: HitlHardwareMetadata`
   - `scenario_id: Literal["CALIB_STEP_MULTISINE", "AST_1A_CALM_TAKEOFF", "AST_1B_CROSSWIND_TAKEOFF", "AST_2A_HIGH_ENERGY_OFFSET_APPROACH", "AST_2B_CROSSWIND_GUST_APPROACH"]`
   - `split_role: Literal["identification_train", "out_of_sample_test"]`
   - `flight_frames: tuple[HitlFlightFrame, ...]` (time-aligned 20–50 Hz X-Plane read-only state + 4-axis Warthog/TPR human inputs `human_pitch`, `human_roll`, `human_yaw`, `human_throttle`, `human_trim`, `human_flaps`)
   - `gaze_samples: tuple[GazeFixationSample, ...] = ()`
   - `physio_samples: tuple[PhysioArousalSample, ...] = ()`
   - `nasa_tlx_score: float | None = Field(default=None, ge=0.0, le=100.0)`

---

## 3. Balanced Session Plan & Leak-Free Identification Pipeline

1. **Counterbalanced Longitudinal Session Generator (`build_counterbalanced_session_plan`)**:
   - Given `participant_index: int`, `session_stage`, and `seed: int`, emits a deterministic Latin-square counterbalanced trial order (`CALIB_STEP_MULTISINE` first, followed by randomized blocks of `1A, 1B, 2A, 2B`), explicitly tagging `CALIB_STEP_MULTISINE` and `AST_1A_CALM_TAKEOFF` rep 1 as `identification_train` and **forcing `1B`, `2A`, `2B` to `out_of_sample_test`**.
   - Attempting to pass a `TrialRecord` with `split_role == "out_of_sample_test"` into `identify_participant_parameters(...)` MUST raise `ValueError("Data leakage prohibited: out-of-sample test trials cannot be used for identification")`!

2. **Empirical Gaze-to-Scan Calibrator (`extract_empirical_scan_intervals`)**:
   - Computes median and IQR revisit intervals $\Delta T_{\text{revisit},i}$ across AOIs from `GazeFixationSample` sequences to objectively set/validate `PerceptualChannelConfig.base_scan_interval_s` without fitting free timing parameters on test trajectories.

3. **Bounded Low-Dimensional Parameter Estimator (`identify_participant_parameters`)**:
   - Uses bounded coordinate/Nelder-Mead/grid-refined least-squares in pure NumPy (keeping `pyproject.toml` free of heavy new mandatory runtime dependencies!) over the compact identifiable vector $\boldsymbol{\theta} = [\tau_0, K_{e,\text{pitch}}, K_{e,\text{roll}}, K_{e,\text{yaw}}, \alpha_m, \sigma_{\text{remnant}}]^T$ on `identification_train` trials only.

4. **Human-Digital Similarity & Proficiency Differentiation Evaluator (`evaluate_human_model_consistency`)**:
   - Compares a participant's `out_of_sample_test` trial against:
     1. Open-loop shadow replay (`given identical human-flown aircraft trajectory, how closely does DM-4Axis-SPM predict the human's 4-axis stick/rudder/stepped-throttle inputs?`);
     2. Closed-loop scenario execution (`comparing external flight parameter envelopes, control PSD band distance, dwell-time Wasserstein-1 distance, and physiological arousal correlation Spearman rho between model urgency U(t) and normalized HR / respiration`).

---

## 4. Phase 4 Test Requirements (`tests/test_phase4_hitl_protocol.py`)

1. **Anti-Leakage Guard Test**: Passing an `out_of_sample_test` trial to `identify_participant_parameters` raises `ValueError`.
2. **Parameter Recovery & Longitudinal Direction Test**:
   - Generate synthetic "Novice" and "Trained" human trials from known ground-truth parameters on `CALIB_STEP_MULTISINE`; verify `identify_participant_parameters` recovers lower delay $\tau_0$, higher internal-model fidelity $\alpha_m$, and tighter tracking error for the "Trained" session, and achieves lower out-of-sample 4-axis prediction MAE and dwell-time Wasserstein distance on `AST_2A` than `Baseline_PID` and `Vanilla_Hess`.
3. **Gaze & Physio Alignment Test**:
   - Verify AOI revisit interval extraction and rank correlation calculation between model urgency $U(t)$ and synthetic HR/respiration series handle missing/blink samples gracefully without `NaN` propagation.
