# Phase 1 Specification: Asynchronous Perceptual Gate & 4-Axis Preview-Intermittent Hess Core

## 1. Phase Goal & Scope

Implement the pure manipulation-layer building blocks so that a digital pilot can control **all four primary flight channels (`pitch`, `roll`, `yaw`, `throttle` + `trim` intent)** directly without delegating any axis to a legacy PID controller:

1. `src/digital_pilot/control/perceptual_gate.py`: Multi-channel asynchronous sample-and-hold perceptual gate with internal-model blind-window extrapolation and channel uncertainty growth.
2. `src/digital_pilot/control/hess_yaw.py`: Dedicated structural pilot rudder model covering takeoff slipstream/P-factor directional control, airborne aileron-rudder interconnect (ARI), and sideslip ($\beta$) suppression.
3. `src/digital_pilot/control/energy_inceptor.py`: Schmitt-trigger, refractory-period discrete stepped throttle and steady-force cognitive elevator-trim controller.
4. `src/digital_pilot/control/four_axis_spm.py`: Unified 4-axis preview-intermittent structural pilot controller (`FourAxisPilotController`) integrating pitch, roll, yaw, and pulsed throttle/trim at fixed internal sub-stepping (`core_period_s = 0.02 s`).

**Phase 1 Constraint**: Phase 1 accepts an optional external mode/scan schedule structure (defaulting to nominal uniform scan intervals and standard mode weights) so Phase 1 is 100% testable before Phase 2 (`tactical_scheduler.py`) is added.

---

## 2. Module 1: `src/digital_pilot/control/perceptual_gate.py`

### 2.1 Mathematical Formulation

Define four tracked perceptual channels $i \in \{\text{"pitch"}, \text{"roll"}, \text{"yaw"}, \text{"airspeed"}\}$.
At simulation/control time $t$ (advancing by $\Delta t > 0$):
- Each channel $i$ has an allocated refresh interval $\Delta T_{\text{scan},i}(t) > 0$, perceptual deadband $d_{e,i} \ge 0$, uncertainty growth rate $\gamma_i > 0$, and extrapolation weight $\kappa_{m,i} \in [0, 1]$.
- Time since last gaze refresh: $\tau_{\text{age},i}(t) = t - t_{\text{last},i}$.
- **Refresh Condition**: When $\tau_{\text{age},i}(t) \ge \Delta T_{\text{scan},i}(t)$ (or on first sample `t_last is None`), channel $i$ refreshes:
  $$\hat{e}_{\text{anchor},i} \leftarrow \operatorname{deadband}\!\big(e_{\text{true},i}(t),\, d_{e,i}\big), \qquad y_{m,\text{anchor},i} \leftarrow \hat{y}_{m,i}(t), \qquad \tau_{\text{age},i} \leftarrow 0, \qquad \Sigma_i \leftarrow \Sigma_{0,i}$$
- **Blind-Window Extrapolation** ($\tau_{\text{age},i}(t) < \Delta T_{\text{scan},i}(t)$):
  $$\hat{e}_i(t) = \hat{e}_{\text{anchor},i} - \kappa_{m,i}\big(\hat{y}_{m,i}(t) - y_{m,\text{anchor},i}\big) e^{-\tau_{\text{age},i} / \tau_{\text{decay},i}}$$
  $$\Sigma_i(t) = \Sigma_{0,i} + \gamma_i \,\tau_{\text{age},i}(t)$$
  where $\hat{y}_{m,i}(t)$ is the latest `internal_model_output` from channel $i$'s `HessPilotCore` (converted to channel error units via `internal_model_to_deg_scale`), representing the pilot's subjective expectation that their own recent stick/rudder input is already reducing the error. When `enabled=False` (for `Vanilla_Continuous_Hess` ablation), $\hat{e}_i(t) = \operatorname{deadband}(e_{\text{true},i}(t), d_{e,i})$ at every step with $\tau_{\text{age},i} = 0$.

### 2.2 Required Classes & Signatures

```python
ChannelName = Literal["pitch", "roll", "yaw", "airspeed"]

class PerceptualChannelConfig(FrozenModel):
    base_scan_interval_s: float = Field(default=0.20, gt=0.0, le=5.0)
    deadband: float = Field(default=0.10, ge=0.0, le=10.0)
    base_uncertainty: float = Field(default=0.05, ge=0.0, le=10.0)
    uncertainty_growth_per_s: float = Field(default=0.50, ge=0.0, le=50.0)
    extrapolation_weight: float = Field(default=0.60, ge=0.0, le=1.0)
    extrapolation_decay_s: float = Field(default=0.80, gt=0.0, le=10.0)
    internal_model_scale: float = Field(default=1.0, ge=0.0, le=100.0)
    initial_phase_offset_s: float = Field(default=0.0, ge=0.0, le=5.0)

class PerceptualGateConfig(FrozenModel):
    enabled: bool = True
    channels: dict[ChannelName, PerceptualChannelConfig]

class ChannelPerceptualSample(FrozenModel):
    channel: ChannelName
    raw_error: float
    perceived_error: float
    age_s: float = Field(ge=0.0)
    uncertainty: float = Field(ge=0.0)
    refreshed: bool

class AsynchronousPerceptualGate:
    def __init__(self, config: PerceptualGateConfig) -> None: ...
    def reset(self) -> None: ...
    def step(
        self,
        raw_errors: Mapping[ChannelName, float],
        internal_model_outputs: Mapping[ChannelName, float],
        dt_s: float,
        *,
        scan_interval_overrides_s: Mapping[ChannelName, float] | None = None,
    ) -> dict[ChannelName, ChannelPerceptualSample]: ...
```

- **Staggered Initialization**: `initial_phase_offset_s` allows channels to stagger refreshes naturally (e.g. `0.00, 0.06, 0.12, 0.18 s`) rather than refreshing all 4 axes on the exact same millisecond.

---

## 3. Module 2: `src/digital_pilot/control/hess_yaw.py`

### 3.1 Mathematical Formulation

`HessYawControlModel` unifies ground directional control and airborne turn coordination using an independent `HessPilotCore` instance:

1. **Ground Roll / Takeoff Roll & Rotation (`on_ground == True` or `agl_ft < ground_transition_agl_ft`)**:
   - Tracking error fed to yaw `HessPilotCore`: magnetic runway/target heading error $e_\psi = \operatorname{wrap}_{180}(\psi_{\text{target}} - \psi_{\text{mag}})$.
   - Propeller P-factor & slipstream feedforward (matching TPR right-rudder anticipation as throttle advances):
     $$u_{\text{ff,ground}} = \delta_{\text{th}} \cdot \Big[b_{\text{low}} + (b_{\text{rot}} - b_{\text{low}})\operatorname{clip}\!\Big(\frac{V_{\text{IAS}}}{V_{\text{rot}}}, 0, 1\Big)\Big] \cdot k_{\text{preview}}$$
2. **Airborne Coordination (`on_ground == False` and `agl_ft >= ground_transition_agl_ft`)**:
   - In coordinated flight (`decrab_active == False`), desired sideslip is $\beta_{\text{ref}} = 0^\circ$. Tracking error is $e_{\text{yaw}} = \beta_{\text{actual}} - \beta_{\text{ref}}$ (note sign convention: in X-Plane, positive $\beta$ means relative wind from the right / nose left, requiring right rudder $+u_{\text{yaw}}$ to step on the ball; make sign explicit via `sideslip_error_sign: Literal[-1, 1] = 1` and verify in unit tests!).
   - In final crosswind flare de-crab (`decrab_active == True`), blend runway heading alignment error with bounded sideslip:
     $$e_{\text{yaw}} = w_{\psi,\text{decrab}} \operatorname{wrap}_{180}(\psi_{\text{rwy}} - \psi_{\text{mag}}) + (1 - w_{\psi,\text{decrab}})(\beta_{\text{actual}} - \beta_{\text{ref}})$$
   - Aileron-Rudder Interconnect (ARI) anticipation feedforward:
     $$u_{\text{ff,air}} = k_{\text{ari}} \cdot u_{\text{roll,cmd}} \cdot k_{\text{preview}}$$
3. **Force Mapping & Unified Output Rate/Accel Limiter**:
   - Advance `HessPilotCore` at fixed `core_period_s = 0.02 s` using perceived yaw error $\hat{e}_{\text{yaw}}$ (with `core.parameters.perceptual_error_deadband_deg` set to `0.0` when external `AsynchronousPerceptualGate` already applies deadband, avoiding double-deadbanding!).
   - Map modeled pedal force $F_{\text{yaw}}$ (N) via `sign * gain_ratio_per_n * effective_force + bias + u_ff`, then pass through a single amplitude (`[-output_limit, output_limit]`), rate (`output_rate_per_s`), and acceleration (`output_acceleration_per_s2`) limiter identical in structure to `RollOutputComposer`.

### 3.2 Required Classes & Signatures

```python
class HessYawMapping(FrozenModel):
    gain_ratio_per_n: float | None = Field(default=None, gt=0.0)
    sign: Literal[-1, 1] | None = None
    bias: float = Field(default=0.0, ge=-1.0, le=1.0)
    deadzone_n: float = Field(default=0.0, ge=0.0)
    sideslip_error_sign: Literal[-1, 1] = 1

    @property
    def calibrated(self) -> bool: ...

class HessYawConfig(FrozenModel):
    parameters: HessParameters
    mapping: HessYawMapping
    core_period_s: float = Field(default=0.02, gt=0.0, le=0.1)
    maximum_sample_gap_s: float = Field(default=0.30, gt=0.0, le=2.0)
    ground_transition_agl_ft: float = Field(default=25.0, ge=0.0, le=200.0)
    rotation_speed_kt: float = Field(default=55.0, gt=20.0, le=120.0)
    takeoff_low_speed_rudder_bias: float = Field(default=0.38, ge=-1.0, le=1.0)
    takeoff_rotate_rudder_bias: float = Field(default=0.12, ge=-1.0, le=1.0)
    ari_gain: float = Field(default=0.18, ge=-1.0, le=1.0)
    preview_authority: float = Field(default=1.0, ge=0.0, le=2.0)
    decrab_heading_weight: float = Field(default=0.65, ge=0.0, le=1.0)
    output_limit: float = Field(default=0.50, gt=0.0, le=1.0)
    output_rate_per_s: float = Field(default=0.60, gt=0.0, le=5.0)
    output_acceleration_per_s2: float = Field(default=2.0, gt=0.0, le=20.0)
    maximum_sideslip_deg: float = Field(default=15.0, gt=0.0, le=45.0)
    maximum_yaw_rate_deg_s: float = Field(default=45.0, gt=0.0, le=180.0)

class HessYawControlModel:
    def __init__(self, config: HessYawConfig) -> None: ...
    def reset(self) -> None: ...
    def raw_tracking_error(
        self,
        snapshot: AircraftStateSnapshot,
        *,
        target_heading_deg: float,
        decrab_active: bool = False,
    ) -> float: ...
    def step(
        self,
        perceived_error_deg: float,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        *,
        roll_command: float = 0.0,
        throttle_command: float = 0.0,
        decrab_active: bool = False,
        urgency: float = 0.0,
    ) -> tuple[float, dict[str, Any]]: ...
```

---

## 4. Module 3: `src/digital_pilot/control/energy_inceptor.py`

### 4.1 Mathematical Formulation

Real pilots operating a Thrustmaster Warthog throttle quadrant do NOT issue 10 Hz micro-oscillations; they adjust throttle in **discrete, event-triggered steps** separated by a cognitive/motor refractory dwell time, and they adjust elevator trim when sustained stick force exceeds comfort thresholds:

1. **Specific Total Energy Error & Airspeed Error**:
   Given target altitude $h_{\text{ref}}$ (ft, optional; if `None`, altitude term is `0`) and target airspeed $V_{\text{ref}}$ (kt):
   $$\Delta h_{\text{m}} = 0.3048 \cdot (h_{\text{ref}} - h_{\text{MSL}}), \qquad \Delta K_{\text{m}} = \frac{(0.514444 V_{\text{ref}})^2 - (0.514444 V_{\text{IAS}})^2}{2 g_0}$$
   Convert total energy deficit back to equivalent feet:
   $$\Delta E_{\text{ft}} = \frac{\Delta h_{\text{m}} + \Delta K_{\text{m}}}{0.3048}, \qquad \Delta L_{\text{ft}} = \frac{\Delta h_{\text{m}} - \Delta K_{\text{m}}}{0.3048}$$
2. **Mode Overrides vs. Schmitt-Trigger Stepped Throttle**:
   - **Deterministic Procedural Regimes**:
     - `TAKEOFF_FULL_POWER` / `GO_AROUND_FULL_POWER`: ramp throttle smoothly at `lever_slewing_rate_per_s` (e.g. `0.80 /s`) to `1.0`.
     - `FLARE_IDLE` / `GROUND_IDLE`: ramp throttle smoothly at `lever_slewing_rate_per_s` to `0.0`.
   - **Closed-Loop Stepped Energy Regime** (`CRUISE`, `DESCENT`, `APPROACH`, `ENERGY_RECOVERY`):
     - Maintain internal held throttle target $\delta_{\text{th,hold}} \in [\delta_{\min}, \delta_{\max}]$ and time since last discrete adjustment $\tau_{\text{since\_step}}$.
     - Trigger a new discrete step **only if** $\tau_{\text{since\_step}} \ge \tau_{\text{refractory}}$ AND $(|\Delta E_{\text{ft}}| \ge \delta_{E,\text{trigger\_ft}} \text{ or } |V_{\text{ref}} - V_{\text{IAS}}| \ge \delta_{V,\text{trigger\_kt}})$:
       $$\Delta \delta_{\text{step}} = \operatorname{clip}\!\big(k_E \Delta E_{\text{ft}} + k_V (V_{\text{ref}} - V_{\text{IAS}}),\, -\Delta_{\text{step,max}},\, \Delta_{\text{step,max}}\big)$$
       Quantize $\Delta \delta_{\text{step}}$ to `minimum_quantum` (e.g. `0.02` ratio) if $|\Delta \delta_{\text{step}}| \ge \text{minimum\_quantum}$; update $\delta_{\text{th,hold}} \leftarrow \operatorname{clip}(\delta_{\text{th,hold}} + \Delta \delta_{\text{step}}, \delta_{\min}, \delta_{\max})$ and reset $\tau_{\text{since\_step}} \leftarrow 0$.
     - Apply physical hand-lever slew rate `lever_slewing_rate_per_s` from current output $\delta_{\text{th}}(t)$ toward $\delta_{\text{th,hold}}$ so lever motion is continuous over 0.1–0.3 s while remaining piecewise-constant (flat dwell plateaus) between steps!
3. **Steady-Force Cognitive Trim Unloading**:
   - Low-pass filter modeled pitch force $\bar{F}_{\text{pitch}}(t)$ with $\tau_f = 1.0\text{ s}$.
   - If $|\bar{F}_{\text{pitch}}(t)| > F_{\text{trim\_threshold\_n}}$ continuously for $\tau_{\text{trim\_hold\_s}}$ (and `agl_ft >= minimum_trim_agl_ft`, respecting the C172 takeoff/initial-climb trim prohibition!), emit a discrete trim step intent `recommended_trim_delta_ratio` and update internal virtual trim neutral offset $\Delta \theta_{\text{trim\_relief}}$ so steady pilot force unloads realistically.

---

## 5. Module 4: `src/digital_pilot/control/four_axis_spm.py`

### 5.1 Unified 4-Axis Controller Contract

`FourAxisPilotController` composes:
- Pitch `HessPilotCore` + preview pitch rate feedforward (`rotation_preview`, `turn_lift_feedforward` $\Delta n = 1/\cos\phi_{\text{ref}} - 1$, and exponential `flare_preview` $\Delta\theta_{\text{flare}} = k_{\text{flare}}(1 - h_{\text{AGL}}/h_{\text{flare},0})$ for $h_{\text{AGL}} \le h_{\text{flare},0}$) + dynamic-pressure scaling option;
- Roll `LateralGuidance` + `HessPilotCore` + bank-rate preview feedforward ($k_{\text{pv,roll}} \dot{\phi}_{\text{ref}}$);
- Yaw `HessYawControlModel`;
- Throttle & Trim `PulsedThrottleTrimController`;
- `AsynchronousPerceptualGate` bridging raw errors and internal-model predictions across all four channels.

### 5.2 Key Method Signatures

```python
class FourAxisSPMConfig(FrozenModel):
    controller_version: str = "1.0.0-ast"
    calibration_status: Literal["candidate_offline_only", "approved_for_simulator_live"] = (
        "candidate_offline_only"
    )
    core_period_s: float = Field(default=0.02, gt=0.0, le=0.1)
    maximum_sample_gap_s: float = Field(default=0.30, gt=0.0, le=2.0)
    pitch_parameters: HessParameters
    pitch_mapping: HessPitchMapping
    pitch_rate_limit_per_s: float = Field(default=0.40, gt=0.0, le=5.0)
    pitch_acceleration_limit_per_s2: float = Field(default=1.20, gt=0.0, le=20.0)
    turn_lift_gain_deg_per_g: float = Field(default=5.345, ge=0.0, le=30.0)
    flare_reference_agl_ft: float = Field(default=20.0, gt=2.0, le=80.0)
    flare_preview_pitch_deg: float = Field(default=4.5, ge=0.0, le=15.0)
    pitch_preview_gain: float = Field(default=0.35, ge=0.0, le=5.0)
    roll_manifest: HessRollManifest
    roll_preview_gain_s: float = Field(default=0.25, ge=0.0, le=5.0)
    yaw_config: HessYawConfig
    energy_config: PulsedEnergyInceptorConfig
    perceptual_gate: PerceptualGateConfig

    @property
    def configuration_hash(self) -> str: ...

class FourAxisPilotController:
    control_model_id = "dm_4axis_spm"

    def __init__(self, config: FourAxisSPMConfig) -> None: ...
    def reset(self) -> None: ...
    def step(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        *,
        lateral_intent: LateralIntent | None = None,
        schedule: TacticalScheduleDirective | None = None,
    ) -> ControlOutput: ...
```

---

## 6. Phase 1 Unit Test Requirements (`tests/test_phase1_four_axis_spm.py`)

1. **Perceptual Gate Tests**:
   - Refreshes occur at configured `base_scan_interval_s` boundaries; between refreshes, `perceived_error` follows internal-model extrapolation and `uncertainty` increases monotonically.
   - `enabled=False` matches instantaneous deadband behavior with zero age.
2. **Yaw Hess Tests**:
   - On ground during takeoff roll (`on_ground=True`, full throttle, `IAS=20 kt`), positive right-rudder feedforward is emitted even before heading error accumulates, and scales down smoothly toward `rotation_speed_kt`.
   - Airborne with positive sideslip (`aero.sideslip_deg = +3.0`) or roll command (`roll_command = +0.25`), `HessYawControlModel` produces bounded, rate-limited coordinating rudder and respects `maximum_sideslip_deg` fail-closed envelope.
3. **Pulsed Energy & Trim Tests**:
   - Under sustained airspeed/energy deficit, throttle changes in discrete steps separated by at least `refractory_s`, remaining constant (zero derivative) on dwell plateaus once lever slewing finishes.
   - Sustained modeled pitch force triggers trim relief above `minimum_trim_agl_ft` and NEVER triggers below `minimum_trim_agl_ft` or on ground.
4. **4-Axis Controller Integration & Import Isolation Tests**:
   - `FourAxisPilotController` produces valid `ControlOutput` (`pitch, roll, yaw, throttle` all owned by `dm_4axis_spm`, zero legacy PID calls).
   - AST inspection confirms zero imports of `simulator.xpc` or `socket` across all new `control/` modules.
   - Deterministic replay: two runs with identical snapshots and `remnant_seed` produce bit-identical `ControlOutput` sequences.
