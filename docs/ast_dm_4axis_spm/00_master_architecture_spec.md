# Master Architecture & Mathematical Specification: Decision- and Attention-Modulated 4-Axis Preview-Intermittent Structural Pilot Model (DM-4Axis-SPM)

## 1. Document Purpose & Scope

This specification defines the staged architecture, mathematical contracts, safety invariants, and verification gates for upgrading the `digital_pilot` manipulation model toward a publication-grade study in *Aerospace Science and Technology (AST)*.

- **Active Development Branch**: `feature/ast-dm-4axis-spm` (branched from `main@b43f921`).
- **Branch Isolation Rule**: All code, configs, tests, and documentation for this work MUST reside on `feature/ast-dm-4axis-spm`. `main` MUST NEVER be modified, reset, or merged into without explicit human review.
- **Target Aircraft & Baseline Scene**: `xplane11.laminar.c172sp.steam` at `CYKF` Runway `08` (`magnetic_heading_deg = 74.0`, `elevation_ft = 1054.0`).
- **Target HITL Hardware Alignment**:
  - Stick (Pitch/Roll): Thrustmaster HOTAS Warthog Joystick (`pilot_input.pitch`, `pilot_input.roll`, trim hat)
  - Throttle & Flaps: Thrustmaster HOTAS Warthog Dual Throttle (`engine.throttle_ratio`, `wing.flap_ratio`)
  - Rudder & Toe Brakes: Thrustmaster TPR Pendular Rudder (`pilot_input.yaw`, `controls.left_brake_ratio`, `controls.right_brake_ratio`)
  - Biometrics & Gaze: Desktop Eye Tracker ($\ge 60\text{ Hz}$ AOI dwell/revisit timing) + Heart Rate (ECG/PPG) & Respiration sensors.

---

## 2. Non-Negotiable Architectural & Safety Invariants

1. **Zero Regression on Existing Baseline**:
   - All existing tests (`303 passed` baseline), `ruff check`, and `mypy src/digital_pilot` (`strict = true`) MUST pass at the end of every phase.
   - Existing `CascadedPidControlModel`, `ClosedLoopMissionController`, `HessControlModel` (`1.3.0`), `HessMissionController` (`residual_over_legacy` default), and `HessRollControlModel` MUST preserve their exact existing behavior and configuration hashes.
2. **Strict Import & Authority Boundary**:
   - No module under `src/digital_pilot/control/` or `src/digital_pilot/cognition/` may import `digital_pilot.simulator.xpc`, `socket`, or any live simulator write gateway.
   - New controllers default to `candidate_offline_only` calibration status. Live X-Plane 11 writes remain **fail-closed** unless an identity-matching `approved_for_simulator_live` calibration record and explicit operator run authorization are supplied.
3. **Strict Typing & Finite-Value Enforcement**:
   - Every configuration, state summary, and result object MUST inherit from `digital_pilot.types.FrozenModel` (`extra="forbid"`), explicitly reject `NaN`/`inf`/`bool`-as-`float`, and expose a deterministic SHA-256 `configuration_hash`.
   - All stochastic elements (`PilotRemnantModel`, Monte Carlo turbulence/initializations) MUST use seeded `numpy.random.Generator` (`np.random.default_rng(seed)`), never global `random` or unseeded `np.random`.
4. **Traceability (`behavior` & `ControlOutput.metadata`)**:
   - Every discrete perceptual refresh, tactical mode transition, stepped throttle/trim pulse, and proactive go-around trigger MUST record causal metadata in `ControlOutput.metadata["dm_4axis_spm"]` and emit `digital_pilot.behavior.point(...)` events so `export-behavior` CSVs capture the complete causal chain.

---

## 3. System Architecture & Staged Module Map

```text
AircraftStateSnapshot (semantic signals only; 50 Hz internal / 10-50 Hz outer)
   │
   ├──► [Phase 2] TacticalModeAndAttentionScheduler (src/digital_pilot/control/tactical_scheduler.py)
   │       ├── Computes Specific Total Energy error (ΔEs), Energy Distribution error (ΔLs),
   │       │   lateral capture margin, and normalized Urgency index U(t) ∈ [0, 1]
   │       ├── Selects TacticalControlMode M(t) with hysteresis (Takeoff, Climb, ApproachPath,
   │       │   EnergyRecovery, FlarePreview, ProactiveGoAround)
   │       ├── Allocates per-channel visual scan intervals ΔT_scan,i(M, U)
   │       └── Modulates physiological Hess parameters: θ_σ(U), ω_nm(U), σ_rem(U)
   │
   ├──► [Phase 1] AsynchronousPerceptualGate (src/digital_pilot/control/perceptual_gate.py)
   │       ├── Updates attended channel i on scheduled gaze delivery t_k^(i)
   │       └── Extrapolates non-attended channels via internal model Δŷ_m,i(t) + uncertainty Σ_i(t)
   │
   └──► [Phase 1] FourAxisPilotController (src/digital_pilot/control/four_axis_spm.py)
           ├── Pitch Channel : Preview feedforward (rotation/flare + turn-lift Δn) + HessPilotCore
           ├── Roll Channel  : LateralGuidance (heading/L1 path/crab) + curvature preview + HessPilotCore
           ├── Yaw Channel   : HessYawControlModel (src/digital_pilot/control/hess_yaw.py)
           │                   Ground P-factor/slipstream bias + Airborne ARI + sideslip β HessPilotCore
           └── Energy/Trim   : PulsedThrottleTrimController (src/digital_pilot/control/energy_inceptor.py)
                               Schmitt-trigger refractory stepped throttle + steady-force trim step
                                   │
                                   ▼
                     Unified Rate/Accel/Amplitude Bounded ControlOutput
                     + Optional Trim/Flap/GoAround Semantic Intent Metadata
```

### Document Index by Implementation Phase

| Phase | Specification Document | Primary Deliverables |
| :--- | :--- | :--- |
| **Phase 1** | `01_phase1_perceptual_gate_and_4axis_core.md` | `perceptual_gate.py`, `hess_yaw.py`, `energy_inceptor.py`, `four_axis_spm.py` + unit tests |
| **Phase 2** | `02_phase2_tactical_mode_and_attention_scheduler.md` | `tactical_scheduler.py` + closed-loop integration into `four_axis_spm.py` + unit tests |
| **Phase 3** | `03_phase3_stability_analysis_and_presim_ablation.md` | `stability_analysis.py`, `ast_presim.py`, `configs/flight_tests/ast_benchmark/*.yaml`, analysis & ablation CLI scripts + tests |
| **Phase 4** | `04_phase4_hitl_longitudinal_protocol_spec.md` | `hitl_protocol.py` (Warthog/TPR/Eye/HR data schemas, session randomizer & out-of-sample parameter estimator) + tests |

---

## 4. Semantic Signal Dictionary Used Across Phases

All modules consume `AircraftStateSnapshot.signals` exclusively via semantic keys already established in `configs/aircraft/xplane11.laminar.c172sp.steam/datarefs.yaml` and `lateral_state.yaml`:

| Semantic Key | Unit | Role in DM-4Axis-SPM |
| :--- | :--- | :--- |
| `attitude.pitch_deg` | `deg` | Pitch tracking feedback ($\theta$) |
| `attitude.roll_deg` | `deg` | Bank tracking feedback ($\phi$) |
| `navigation.heading_deg` | `deg_mag` | Magnetic heading feedback ($\psi_{\text{mag}}$) |
| `navigation.heading_true_deg` | `deg_true` | True heading for wind-crab angle |
| `navigation.track_true_deg` | `deg_true` | Ground track ($\chi_{\text{true}}$) for path following |
| `airspeed.indicated_kt` | `kt` | Indicated airspeed ($V_{\text{IAS}}$) for pitch/energy/stall margins |
| `airspeed.true_kt` | `kt` | True airspeed ($V_{\text{TAS}}$) for turn kinematics & dynamic pressure |
| `altitude.msl_ft` | `ft` | Indicated altitude MSL ($h_{\text{MSL}}$) |
| `altitude.agl_ft` | `ft` | Radar/geometric altitude AGL ($h_{\text{AGL}}$) for rotation, flare & approach gates |
| `vertical_speed.fpm` | `ft/min` | Vertical speed ($\dot{h}$) for level-off, glideslope & flare |
| `aero.sideslip_deg` | `deg` | Aerodynamic sideslip ($\beta$) for coordinated rudder channel |
| `rates.pitch_deg_s`, `rates.roll_deg_s`, `rates.yaw_deg_s` | `deg/s` | Body rates ($q, p, r$) for envelope checks & damping diagnostics |
| `airframe.on_ground` | `bool` | Ground-to-air transition gate |
| `ground.speed_mps` | `m/s` | Groundspeed ($V_g$) for rollout & path lookahead |
| `engine.throttle_ratio` | `ratio` `[0,1]` | Readback of current throttle lever state |
| `controls.elevator_trim_ratio` | `ratio` `[-1,1]` | Readback of current elevator trim state |
| `wing.flap_ratio` | `ratio` `[0,1]` | Readback of current flap deployment |

---

## 5. Proficiency Parameter Anchors (Novice vs. Skilled Longitudinal Design)

To model the within-subject longitudinal HITL evolution (`Session 1: Pre-Training Novice` $\to$ `Session 2: Post-Training Skilled`), all skill differences are parameterized through an explicit, monotonic `ProficiencyProfileConfig` while keeping aircraft aerodynamics, safety limits, and inceptor mappings identical:

| Mechanism Dimension | Novice Anchor (`skill_score = 0.15`) | Skilled Anchor (`skill_score = 0.85`) | Observable Effect |
| :--- | :--- | :--- | :--- |
| Central / Trend Delay ($\tau_0, \tau_1$) | `0.22 s`, `0.12 s` | `0.14 s`, `0.08 s` | Slower onset & larger phase lag in novices |
| Base Visual Refresh Interval ($\Delta T_{\text{scan},0}$) | `0.45 s` (tunnel-vision prone: `1.8x` penalty on non-primary axes) | `0.22 s` (balanced scan: `1.2x` non-primary ratio) | Pronounced stair-step intermittent corrections & cross-axis neglect in novices |
| Internal Model Fidelity ($\alpha_m, \Delta T_2$) | `0.76`, `+0.12 s` | `0.98`, `+0.01 s` | Poor blind-window extrapolation & over-correction in novices |
| Perceptual Deadbands ($d_e, d_{\dot{e}}, d_\beta$) | `0.25 deg`, `0.40 deg/s`, `1.2 deg` | `0.08 deg`, `0.15 deg/s`, `0.35 deg` | Larger drift before corrective pulse in novices |
| Preview Gain Multiplier ($K_{pv}$) | `0.25` (mostly reactive compensatory) | `1.00` (proactive rotation/turn/flare preview) | Late flare & turn-entry altitude drop in novices |
| Urgency Gain Surge ($\lambda_{ke}, \lambda_{nm}$) | High surge (`+0.45` gain boost under stress) | Controlled (`+0.10` gain boost, smooth rate damping) | Stress-induced over-control / 0.4–0.8 Hz PIO in novices under crosswind/gusts |
| Throttle Refractory & Threshold ($\tau_{\text{ref}}, \delta_{E,\text{th}}$) | `4.0 s`, `25 ft` (erratic large steps or late reaction) | `2.0 s`, `10 ft` (timely small stepped energy corrections) | Speed excursions on high-energy approach in novices |
