# Phase 3 Specification: Time-Frequency Stability / PIO Analysis & 4-Scenario Pre-Simulation Ablation Suite

## 1. Phase Goal & Scope

Provide the publication-grade theoretical analysis engine and deterministic pre-simulation benchmark suite required for the *Aerospace Science and Technology (AST)* paper before running human-in-the-loop (HITL) trials:

1. `src/digital_pilot/control/stability_analysis.py` & `scripts/analyze_ast_stability.py`:
   - Frequency-domain describing-function & loop-transfer analysis quantifying crossover frequency $\omega_c$, effective phase margin $\phi_m$, gain margin $G_m$, and PIO susceptibility across scan refresh interval $\bar{T}_s$, urgency $U$, and Novice vs. Skilled internal-model parameters.
2. `configs/flight_tests/ast_benchmark/` (`1a_calm_takeoff.yaml`, `1b_crosswind_takeoff.yaml`, `2a_high_energy_offset_approach.yaml`, `2b_crosswind_gust_approach.yaml`):
   - Versioned benchmark scenario configs shared identically between offline pre-simulation, X-Plane 11 closed-loop simulation, and HITL trials.
3. `src/digital_pilot/ast_presim.py` & `scripts/run_ast_presim_ablation.py`:
   - Deterministic coupled 6-DOF C172SP physics testbed (for fast reproducible offline Monte Carlo sweeps without requiring X-Plane to be open) + Quantitative Human-Likeness & Trajectory Metrics (`PSD`, pulse dwell-time distributions, Wasserstein-1 distance, zero-crossing rate, touchdown/climb dispersion, Go-Around rate) across the **5-model Ablation Matrix**.

---

## 2. Module 1: `src/digital_pilot/control/stability_analysis.py`

### 2.1 Quasi-Linear / Describing-Function Loop Equations

For a sinusoidal tracking error of amplitude $A > d_e$ and angular frequency $\omega \in [\omega_{\min}, \omega_{\max}]$ (e.g., `200` log-spaced points in `[0.05, 15.0] rad/s`):

1. **Continuous Deadband Sinusoidal-Input Describing Function (SIDF)**:
   For `deadband(e, d_e) = sign(e) * max(0, |e| - d_e)`:
   - If $A \le d_e$: $N_d(A) = 0$.
   - If $A > d_e$: let $\psi_d = \arcsin(d_e / A)$, then exact fundamental harmonic gain is:
     $$N_d(A) = 1 - \frac{2}{\pi}\Big(\psi_d + \frac{d_e}{A}\sqrt{1 - (d_e / A)^2}\Big)$$
2. **Asynchronous Perceptual Sample-and-Hold + Internal-Model Extrapolation Equivalent Transfer**:
   For effective channel scan interval $\bar{T}_s \ge 0$:
   - Pure sample-and-hold ZOH frequency response:
     $$H_{\text{sh}}(j\omega; \bar{T}_s) = \begin{cases} 1, & \bar{T}_s = 0 \\[4pt] \dfrac{1 - e^{-j\omega \bar{T}_s}}{j\omega \bar{T}_s}, & \bar{T}_s > 0 \end{cases}$$
     which introduces phase lag $\angle H_{\text{sh}}(j\omega) = -\frac{1}{2}\omega \bar{T}_s$!
   - When internal-model blind-window extrapolation weight $\kappa_m \in [0, 1]$ and fidelity $\alpha_m$ are active, compute both the analytical frequency-domain response and an optional empirical FFT describing-function check `empirical_describing_function(...)` directly simulated through `AsynchronousPerceptualGate` + `HessPilotCore` to cross-verify analytical accuracy!
3. **Central Strategy, Neuromuscular & Proprioceptive-Internal-Model Loop**:
   - Filtered derivative $D(j\omega) = \dfrac{j\omega}{1 + j\omega / (2\pi f_c)} e^{-j\omega \tau_1}$.
   - Effective operating-point strategy blend $\bar{\sigma}(A, \omega, U)$ evaluated at RMS error rate $\dot{E}_{\text{rms}} = \frac{1}{\sqrt{2}} A \omega N_d(A)$.
   - Forward sensory-central transfer:
     $$Y_{\text{vis}}(j\omega) = Y_{de} N_d(A) H_{\text{sh}}(j\omega; \bar{T}_s)\Big[(1 - \bar{\sigma}) K_e^{\text{eff}}(U) + \bar{\sigma} K_{\dot{e}} D(j\omega)\Big] e^{-j\omega \tau_0}$$
   - Inner neuromuscular + proprioceptive + internal-model closed loop:
     $$Y_{pn}(j\omega) = \frac{\omega_{nm}^{\text{eff}}(U)^2}{(j\omega)^2 + 2\zeta_{nm}\omega_{nm}^{\text{eff}}(U)(j\omega) + \omega_{nm}^{\text{eff}}(U)^2}$$
     $$Y_m(j\omega) = \frac{\alpha_m K_{2,\text{true}}}{(1 + j\omega (T_{2,\text{true}} + \Delta T_2))^{k-1}}, \qquad Y_f(j\omega) = \frac{K_1 j\omega}{j\omega + 1/T_1}$$
     $$Y_{\text{inner}}(j\omega) = \frac{Y_{pn}(j\omega)}{1 + Y_{pn}(j\omega)\big(1 + Y_m(j\omega)\big)Y_f(j\omega)}$$
   - Pilot force-to-inceptor transfer $Y_p(j\omega) = G_{\text{map}} \, Y_{\text{vis}}(j\omega) \, Y_{\text{inner}}(j\omega)$, multiplied by linearized C172SP pitch/roll plant $Y_c(j\omega)$ (configured with identified C172SP short-period & roll-subsidence parameters from `configs/calibrations/hess_roll/` and C172 flight-dynamics constants).
4. **Stability & PIO Metrics Returned in `LoopStabilitySummary(FrozenModel)`**:
   - `crossover_frequency_rad_s: float | None` (where $|L(j\omega_c)| = 1$)
   - `phase_margin_deg: float | None` ($180^\circ + \angle L(j\omega_c)$)
   - `phase_crossover_frequency_rad_s: float | None` (where $\angle L(j\omega_\pi) = -180^\circ$)
   - `gain_margin_db: float | None`
   - `closed_loop_peak_resonance_db: float` ($\max_\omega |T(j\omega)|_{\text{dB}}$, where $T = L / (1 + L)$; values $> 6\text{ dB}$ flag classical PIO tendency!)
   - `pio_susceptible: bool` (`phase_margin_deg < 15.0` or `closed_loop_peak_resonance_db > 6.0`).

### 2.2 CLI Script: `scripts/analyze_ast_stability.py`

Accepts `--output-dir <path>` and generates:
- `stability_summary.json`: Novice vs. Skilled Bode metrics, sensitivity across $(\bar{T}_s \in [0.05, 1.0]\text{ s}) \times (U \in [0.0, 1.0])$, and analytical vs. time-domain empirical FFT verification residuals.
- `bode_novice_vs_skilled.png` & `phase_margin_contour.png` (using `matplotlib` if installed; gracefully skip PNG rendering with a clear flag if `matplotlib` is absent so core `pyproject.toml` tests never fail on headless environments).

---

## 3. Benchmark Scenario Configurations (`configs/flight_tests/ast_benchmark/`)

Create a strict `AstBenchmarkScenario(FrozenModel)` schema and four YAML files:

1. `1a_calm_takeoff.yaml`:
   - `scenario_id: AST_1A_CALM_TAKEOFF`, CYKF Rwy 08 threshold stationary (`IAS = 0 kt`, `heading_mag = 74.0`, `flaps = 0.0`, `wind_speed_kt = 0.0`), target rotation `55 kt`, climb `75 kt` to `1600 ft MSL`, duration `95 s`.
2. `1b_crosswind_takeoff.yaml`:
   - `scenario_id: AST_1B_CROSSWIND_TAKEOFF`, same initial geometry, steady right crosswind `9.0 kt` (`wind_direction_true_deg = 156.0`) + seeded Dryden/sinusoidal gust amplitude `2.0 kt`, duration `95 s`.
3. `2a_high_energy_offset_approach.yaml`:
   - `scenario_id: AST_2A_HIGH_ENERGY_OFFSET_APPROACH`, airborne `4500 m` before Rwy 08 threshold, **lateral offset `+120.0 m` (right of centerline)**, altitude `1920 ft MSL` (`+120 ft` above nominal 3-deg glideslope), `IAS = 77.0 kt` (`+12 kt` above `65 kt` target), `flaps = 0.333`, calm `3.0 kt` headwind, duration `130 s`.
4. `2b_crosswind_gust_approach.yaml`:
   - `scenario_id: AST_2B_CROSSWIND_GUST_APPROACH`, airborne `5000 m` before Rwy 08 threshold on nominal centerline (`1850 ft MSL`, `65.0 kt`, `flaps = 0.333`), `11.0 kt` left crosswind + low-altitude (`< 350 ft AGL`) gust/tailwind shear profile with configurable `severity: Literal["recoverable", "go_around_boundary"]`, duration `140 s`.

---

## 4. Module 2: `src/digital_pilot/ast_presim.py` & `scripts/run_ast_presim_ablation.py`

### 4.1 Coupled C172SP Pre-Simulation Plant (`CoupledC172PreSimPlant`)

To run fast, 100% deterministic offline Monte Carlo ablations (`5 models x 4 scenarios x N seeds`) in CI and pre-HITL tuning:
- Implement a self-contained, physically consistent 6-DOF kinematic + aerodynamic C172SP surrogate plant in `src/digital_pilot/ast_presim.py` producing standard `AircraftStateSnapshot` objects at `50 Hz` (`dt = 0.02 s`):
  - Ground roll dynamics: thrust vs. speed/throttle, rolling friction, nosewheel/rudder yaw authority, **propeller P-factor / helical slipstream left-yaw moment** proportional to $\delta_{\text{th}} (1 - V/V_{\text{scale}})$, crosswind weathercocking ($C_{n\beta}$) & dihedral roll ($C_{l\beta}$);
  - Airborne longitudinal dynamics: lift curve $C_L(\alpha, \delta_f, \delta_e)$, drag polar $C_D = C_{D0}(\delta_f) + k C_L^2$, short-period pitch dynamics, elevator trim moment, ground effect during flare;
  - Airborne lateral-directional dynamics: roll subsidence ($\tau_p \approx 0.14\text{ s}$ matching X-Plane C172SP identification!), adverse yaw from aileron ($C_{n\delta_a}$), sideslip weathercock stability & damping, rudder power ($C_{n\delta_r}, C_{Y\delta_r}$), and wind/shear vector kinematics in runway/earth coordinates.
- **Strict Labeling**: Every output generated by `CoupledC172PreSimPlant` MUST carry `simulation_fidelity = "offline_coupled_6dof_presim"`, never mislabeled as live `xpc` telemetry!

### 4.2 Quantitative Trajectory & Human-Likeness Metrics (`AstTrialMetrics`)

For every simulated or HITL trial, compute:
1. **External Flight Performance**:
   - `cross_track_rmse_m`, `max_abs_cross_track_m`
   - `airspeed_rmse_kt`, `glidepath_altitude_rmse_ft`
   - `sideslip_rms_deg`, `max_abs_bank_deg`
   - `touchdown_along_m`, `touchdown_sink_fpm`, `go_around_triggered`
2. **Microscopic 4-Axis Human-Likeness & Intermittency Metrics**:
   - `control_zero_crossing_rate_hz: dict[str, float]` (rate of control velocity sign reversals)
   - `control_dwell_durations_s: dict[str, tuple[float, ...]]` (intervals where $|\dot{u}_i| < \epsilon_{\text{dwell}}$)
   - `throttle_discrete_step_count: int`
   - `control_psd_band_power: dict[str, dict[str, float]]` (power split across low `<0.3 Hz`, primary manual band `0.3–1.2 Hz`, PIO band `1.2–3.0 Hz`, and high-frequency chatter `>3.0 Hz`)
   - `wasserstein_1d(u_samples, v_samples) -> float` (exact 1D Earth Mover's Distance implemented cleanly in NumPy via sorted quantile integration, zero extra dependencies!) for comparing candidate controllers against reference human/synthetic-human distributions.

### 4.3 CLI Runner: `scripts/run_ast_presim_ablation.py`

Runs the 5-model ablation (`M0_PID`, `M1_Vanilla_Hess`, `M2_PISPM_NoScheduler`, `M3_DM_4Axis_Skilled`, `M4_DM_4Axis_Novice`) across `1A, 1B, 2A, 2B` (`--seeds 5` default, configurable) and writes:
- `ablation_summary.json` & `ablation_table.md` (ready for AST manuscript tables!)
- Per-condition timeseries CSVs & optional PNG comparison plots.

---

## 5. Phase 3 Test Requirements (`tests/test_phase3_stability_and_presim.py`)

1. **Describing Function & Stability Properties**:
   - `N_d(A)` is `0` for $A \le d_e$, strictly increasing toward `1.0` as $A / d_e \to \infty$.
   - Increasing scan interval $\bar{T}_s$ or central delay $\tau_0$ strictly decreases `phase_margin_deg`.
   - Novice high-urgency parameter anchor exhibits significantly lower phase margin and higher `closed_loop_peak_resonance_db` than Skilled anchor.
2. **Pre-Simulation Ablation Sanity & Differentiation**:
   - In Scenario `1A` / `1B`, `M3_DM_4Axis_Skilled` maintains runway centerline (`max_abs_cross_track_m < 12 m`) and achieves positive climb using `HessYawControlModel` without legacy PID.
   - In Scenario `2A` (`+120 ft, +12 kt, +120 m` offset), `M3_DM_4Axis_Skilled` enters `ENERGY_RECOVERY_INTERCEPT`, steps throttle down discretely (`throttle_discrete_step_count >= 1` and `<= 15`, unlike PID's hundreds of continuous updates), and achieves substantially lower final-approach cross-track & speed error than `M1_Vanilla_Hess` / `M2_PISPM_NoScheduler`.
   - In Scenario `2B` (`go_around_boundary` severity), `M3_DM_4Axis_Skilled` triggers `PROACTIVE_GO_AROUND` safely before ground impact.
