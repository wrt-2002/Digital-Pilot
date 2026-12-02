# Phase 2 Specification: Tactical Control-Mode & Channel-Attention Scheduler

## 1. Phase Goal & Scope

Implement the decision-to-manipulation coupling layer in `src/digital_pilot/control/tactical_scheduler.py` and wire it cleanly into `FourAxisPilotController` (`src/digital_pilot/control/four_axis_spm.py`).

This module answers the central AST research question on cognitive-control coupling:
> *How does tactical mode switching, energy-state allocation, and urgency-driven visual attention scheduling improve closed-loop trajectory stability and human behavioral similarity over a fixed-structure multi-loop Hess controller?*

---

## 2. Tactical Control Modes & Hysteresis State Machine

Define `TacticalControlMode(StrEnum)`:

1. `GROUND_ROLL_ALIGNMENT`: Active when `on_ground == True` and phase in `{"TAKEOFF_ROLL", "ROLLOUT", "STOP", "BEFORE_TAKEOFF"}`. Prioritizes heading/centerline yaw + crosswind wing-down roll (`a_crosswind_roll = k_xwind * v_crosswind_kt`).
2. `ROTATION_TRANSITION`: Active during `ROTATE` or (`TAKEOFF_ROLL` with `IAS >= rotation_speed_kt`). Activates smooth pitch rotation preview ramp toward `rotation_pitch_deg` while blending rudder from ground heading to climb coordination.
3. `CLIMB_SPEED_PRIORITY`: Active in `INITIAL_CLIMB`, `CLIMB`, `GO_AROUND` (`throttle = 1.0`, pitch tracks airspeed error + base climb attitude).
4. `CRUISE_PATH_BALANCE`: Active in `LEVEL_OFF`, `CRUISE`, `RETURN`, `DESCENT` under nominal energy margins (`|ΔEs| < energy_recovery_enter_ft`).
5. `ENERGY_RECOVERY_INTERCEPT`: **Tactical Decision Mode** entered during `RETURN`, `DESCENT`, or `APPROACH` ($h_{\text{AGL}} > \text{go\_around\_gate\_agl\_ft}$) when excess/deficit total energy $|\Delta E_{\text{ft}}| \ge \text{energy\_recovery\_enter\_ft}$ (e.g., `+80 ft` equivalent in Scenario `2A`) OR lateral offset $|y_{\text{cross}}| \ge \text{intercept\_offset\_enter\_m}$ (e.g., `80 m`):
   - Re-allocates pitch reference weights $(w_h, w_V)$ to prevent diving past $V_{\text{fe}} / V_{\text{approach}} + 15\text{ kt}$ while commanding immediate stepped throttle reduction/addition;
   - Widens lookahead capture aggressiveness bounded by approach bank limits (`approach_bank_limit_deg = 18.0`);
   - Exits back to `APPROACH_PATH_TRACK` / `CRUISE_PATH_BALANCE` with **hysteresis** (`|ΔEs| <= energy_recovery_exit_ft` and `|y_cross| <= intercept_offset_exit_m` held for `mode_hold_min_s = 1.5 s`) to guarantee chattering-free switching!
6. `APPROACH_PATH_TRACK`: Stabilized glidepath & centerline tracking (`APPROACH` phase within capture corridor); balances pitch glidepath tracking ($w_h = 0.70, w_V = 0.30$) with pulsed energy throttle.
7. `FLARE_DECRAB_PREVIEW`: Entered when `phase == FLARE` or (`phase == APPROACH` and $h_{\text{AGL}} \le \text{flare\_entry\_agl\_ft}$ and NOT in `PROACTIVE_GO_AROUND`):
   - Commands `FLARE_IDLE` throttle ramp, activates exponential flare pitch preview, and activates `decrab_active = True` on `HessYawControlModel` to align nose with runway heading against crosswind!
8. `PROACTIVE_GO_AROUND`: **Irreversible Safety Decision Latch** entered during `APPROACH` or `FLARE` when $h_{\text{AGL}} \le \text{go\_around\_gate\_agl\_ft}$ (e.g., `250 ft AGL` primary gate or `100 ft AGL` final gate) AND any instability criterion persists for `instability_confirm_s` (e.g. `1.0 s`):
   - $|y_{\text{cross}}| > \text{max\_approach\_cross\_track\_m}$ (`60 m` at `250 ft AGL`), OR
   - $|V_{\text{IAS}} - V_{\text{ref}}| > \text{max\_approach\_speed\_error\_kt}$ (`10 kt`), OR
   - $\text{vertical\_speed\_fpm} < -\text{max\_approach\_sink\_fpm}$ (`-800 fpm`), OR
   - $|\phi| > \text{max\_approach\_bank\_deg}$ (`20 deg`).
   - Once latched, remains in `PROACTIVE_GO_AROUND` (`throttle = 1.0`, climb pitch reference, wings-level/runway-heading lateral intent, `recommended_flap_ratio = 0.333`) until reset or climb completion!

---

## 3. Normalized Urgency Index, Attention Allocation & Parameter Modulation

### 3.1 Normalized Task Urgency $U(t) \in [0, 1]$

Compute smooth instantaneous urgency from normalized error margins and phase criticality:
$$u_{\text{raw}}(t) = \operatorname{clip}\!\Big(w_E \frac{|\Delta E_{\text{ft}}|}{E_{\text{norm}}} + w_y \frac{|y_{\text{cross}}|}{y_{\text{norm}}} + w_V \frac{|V_{\text{ref}} - V_{\text{IAS}}|}{V_{\text{norm}}} + w_\beta \frac{|\beta|}{\beta_{\text{norm}}} + b_{\text{phase}},\, 0.0,\, 1.0\Big)$$
Filter $u_{\text{raw}}(t)$ through a first-order physiological arousal filter ($\tau_U = 0.6\text{ s}$) to obtain $U(t) \in [0, 1]$ (which serves as the direct model-side correlate for HITL heart-rate / respiration arousal!).

### 3.2 Dynamic 4-Axis Visual Scan Allocation $\Delta T_{\text{scan},i}(M, U)$

Each `TacticalControlMode` $M$ defines base attention priority weights $\pi_i(M) > 0$ ($\sum_i \pi_i(M) = 1$) across `{"pitch", "roll", "yaw", "airspeed"}`:
- e.g., `GROUND_ROLL_ALIGNMENT`: high priority on `"yaw"` (runway centerline) and `"airspeed"` ($V_{\text{rot}}$ callout);
- `ENERGY_RECOVERY_INTERCEPT`: high priority on `"airspeed"` and `"roll"` (intercept);
- `FLARE_DECRAB_PREVIEW`: high priority on `"pitch"` (runway aimpoint/flare height) and `"yaw"` (de-crab alignment).

Further adjust priority by channel uncertainty/error salience $s_i(t) = \pi_i(M)\big(1 + \eta_s \Sigma_i(t)\big)$, normalize $\tilde{\pi}_i(t) = s_i(t) / \sum_j s_j(t)$, and compute channel refresh intervals given total attention scan budget $B_{\text{scan}}(U)$:
$$\Delta T_{\text{scan},i}(t) = \operatorname{clip}\!\Big(\frac{T_{\text{cycle}}(U)}{4\,\tilde{\pi}_i(t)},\, \Delta T_{\min},\, \Delta T_{\max}\Big)$$
- **Skill Differentiation**:
  - For **Skilled** profiles, $T_{\text{cycle}}(U)$ tightens moderately under high urgency (`1.0 -> 0.80x` faster scan) with a bounded minimum floor on secondary channels so no axis is starved.
  - For **Novice** profiles (`tunnel_vision_gain > 0`), high urgency concentrates $\tilde{\pi}_i$ sharply onto the single largest-error channel ($\tilde{\pi}_i \propto s_i^{1 + \kappa_{\text{tunnel}} U}$), **starving secondary channels** ($\Delta T_{\text{scan,secondary}} \uparrow$ up to `1.2 s`) — mathematically reproducing **cognitive tunneling**!

### 3.3 Urgency-Driven Hess Parameter Modulation

Rather than mutating frozen `HessParameters` objects unsafely, add a lightweight per-step modulation hook `HessRuntimeModulation(FrozenModel)` accepted by an extended method `HessPilotCore.step_modulated(...)` (keeping `HessPilotCore.step(error, dt)` 100% unchanged for backward compatibility!):
- Effective error gain: $K_e^{\text{eff}}(U) = K_e (1 + \lambda_{ke} U)$
- Effective sigma threshold: $\theta_\sigma^{\text{eff}}(U) = \theta_\sigma \max(0.1,\, 1 - \lambda_\sigma U)$
- Effective neuromuscular natural frequency: $\omega_{nm}^{\text{eff}}(U) = \omega_{nm} (1 + \lambda_{nm} U)$ (implemented via fast pre-computed or exact 2x2 ZOH update when $|\omega_{nm}^{\text{eff}} - \omega_{\text{cached}}| > 0.05\text{ rad/s}$)
- Effective remnant scale: $s_{\text{rem}}(U) = 1 + \lambda_{\text{rem}} U$.

---

## 4. Required Interfaces in `src/digital_pilot/control/tactical_scheduler.py`

```python
class TacticalControlMode(StrEnum):
    GROUND_ROLL_ALIGNMENT = "GROUND_ROLL_ALIGNMENT"
    ROTATION_TRANSITION = "ROTATION_TRANSITION"
    CLIMB_SPEED_PRIORITY = "CLIMB_SPEED_PRIORITY"
    CRUISE_PATH_BALANCE = "CRUISE_PATH_BALANCE"
    ENERGY_RECOVERY_INTERCEPT = "ENERGY_RECOVERY_INTERCEPT"
    APPROACH_PATH_TRACK = "APPROACH_PATH_TRACK"
    FLARE_DECRAB_PREVIEW = "FLARE_DECRAB_PREVIEW"
    PROACTIVE_GO_AROUND = "PROACTIVE_GO_AROUND"

class HessRuntimeModulation(FrozenModel):
    ke_multiplier: float = Field(default=1.0, gt=0.0, le=5.0)
    sigma_threshold_multiplier: float = Field(default=1.0, gt=0.0, le=5.0)
    neuromuscular_freq_multiplier: float = Field(default=1.0, gt=0.0, le=3.0)
    remnant_multiplier: float = Field(default=1.0, ge=0.0, le=5.0)

class TacticalScheduleDirective(FrozenModel):
    mode: TacticalControlMode
    mode_changed: bool
    urgency: float = Field(ge=0.0, le=1.0)
    specific_energy_error_ft: float
    energy_distribution_error_ft: float
    cross_track_error_m: float
    resolved_pitch_reference_deg: float
    resolved_target_airspeed_kt: float
    resolved_target_heading_deg: float
    throttle_regime: Literal[
        "TAKEOFF_FULL_POWER",
        "GO_AROUND_FULL_POWER",
        "FLARE_IDLE",
        "GROUND_IDLE",
        "STEPPED_ENERGY",
    ]
    decrab_active: bool
    go_around_triggered: bool
    recommended_flap_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    scan_intervals_s: dict[ChannelName, float]
    modulation: HessRuntimeModulation
    reason: str

class TacticalSchedulerConfig(FrozenModel):
    enabled: bool = True
    # Thresholds, hysteresis windows, mode priority tables, urgency filter tau,
    # tunnel_vision_gain, and modulation lambdas ...

class TacticalModeAndAttentionScheduler:
    def __init__(
        self,
        config: TacticalSchedulerConfig,
        runway: RunwayGeometry | None = None,
    ) -> None: ...
    def reset(self) -> None: ...
    def step(
        self,
        guidance: MissionGuidance,
        snapshot: AircraftStateSnapshot,
        dt_s: float,
        *,
        channel_uncertainties: Mapping[ChannelName, float] | None = None,
    ) -> TacticalScheduleDirective: ...
```

---

## 5. Phase 2 Unit Test Requirements (`tests/test_phase2_tactical_scheduler.py`)

1. **Energy Recovery & Hysteresis Test**:
   - Injecting Scenario `2A` initial state (`+120 ft` high, `+12 kt` fast, `120 m` cross-track offset in `APPROACH`/`RETURN`) transitions immediately to `ENERGY_RECOVERY_INTERCEPT`, commands reduced stepped throttle without pitching nose-down into overspeed, and does NOT oscillate back and forth across boundary noise due to hysteresis + `mode_hold_min_s`.
2. **Proactive Go-Around Latch Test**:
   - Below `250 ft AGL` with sustained `>60 m` cross-track error or `<-800 fpm` sink rate for `>= 1.0 s`, scheduler latches `PROACTIVE_GO_AROUND`, sets `throttle_regime="GO_AROUND_FULL_POWER"`, positive climb pitch reference, and `behavior` records `tactical.go_around_triggered`.
3. **Cognitive Tunneling vs. Balanced Attention Test**:
   - Under identical high-urgency roll/sideslip disturbance (`U > 0.7`), the `Novice` scheduler config stretches secondary pitch/airspeed scan intervals significantly wider than the `Skilled` scheduler config while both keep all intervals finite and within `[min_scan_s, max_scan_s]`.
4. **Backward Compatibility of `HessPilotCore`**:
   - Calling `HessPilotCore.step(error, dt)` produces the exact same floating-point result as `main@b43f921`; `step_modulated` with identity multipliers (`1.0`) also matches `step` bit-for-bit.
