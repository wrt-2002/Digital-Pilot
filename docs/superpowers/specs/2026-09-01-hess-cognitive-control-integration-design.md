# Hess Cognitive-Control Integration Design

## Status and scope

This specification upgrades the existing `digital-pilot` architecture so the previously
implemented Hess structural pilot can execute semantic cognitive flight targets. It is an offline
and shadow-development change only. It does not authorize live X-Plane writes, change the historic
G12/G13/G14 conclusions, or claim that the Hess/X-Plane control mapping is calibrated.

The user's supplied task specification explicitly pre-approves the normal design and implementation
checkpoints. The implementation must still stop if it would require inventing calibration values,
weakening safety checks, or expanding live-write authority.

## Existing code facts

The current shadow path is:

```text
AircraftAdapter.fixture_snapshot()/read_snapshot()
  -> AircraftStateSnapshot
  -> perception + SOP + production
  -> DynamicControlCognitiveLoop.step()
  -> FlightGuidanceCommand
  -> CascadedPidControlModel.compute()
  -> ControlOutput
  -> SafetySupervisor.review()
  -> telemetry only (no writer is present)
```

The current full-mission path is:

```text
AircraftAdapter/readback
  -> AircraftStateSnapshot
  -> FullMissionStateMachine._transition() + _guidance()
  -> MissionGuidance
  -> ClosedLoopMissionController.compute()
  -> ControlOutput
  -> FullMissionExecutor._verify_snapshot()
  -> FlightControlAuthorityManager.issue_permit()
  -> ControlledFlightGateway.write_controls()
  -> independent CTRL readback
  -> mission_audit.jsonl
```

The standard `FlightGuidanceCommand` is defined in `src/digital_pilot/types.py`. The shadow
cognitive loop creates it in `src/digital_pilot/cognition/loops.py`. Full mission currently uses a
mission-specific `MissionGuidance` and computes PID output inside the state-machine step. The final
write is centralized in `FullMissionExecutor._write_control`; the Hess code must never call it.

The source Hess implementation is the MIT-licensed project at
`F:/00文件/BUAA/00-研1/00_组会/20260722-0729/数字人/digital_pilot_platform`. Its implemented
continuous-control capability is one pitch tracking channel. It contains real stateful `tau0` and
`tau1` sample delays, error-rate estimation, sigma blending, `Yde`, proprioceptive feedback `Yf`,
pilot internal model `Ym`, second-order neuromuscular dynamics `Ypn`, and deterministic coloured
remnant. It does not implement roll, yaw, or throttle controllers.

## Considered approaches

### Selected: vendored mathematical core plus a project-native adapter

Reuse the MIT-licensed Hess equations and parameter values in focused modules under
`src/digital_pilot/control/`, retain attribution, and adapt only their inputs and outputs. This keeps
the handoff project portable and concentrates current-project knowledge in one adapter.

### Rejected: runtime import from the other workspace

This produces fewer local changes but creates a non-portable undeclared dependency on a sibling
checkout and risks package-name collisions.

### Rejected: rewrite a second Hess model

A native rewrite could look stylistically uniform but would duplicate the mathematical model and
invite equation and parameter drift. It conflicts with the requirement to reuse the existing
implementation.

## Target architecture

```text
AircraftStateSnapshot
        |
        +--> perception / attention / cognition / SOP / mission
        |                         |
        |                         v
        |              FlightGuidanceCommand
        |                         |
        |                         v
        |               CognitiveTargetHold
        |                         |
        +-------------------------+------+
                                          v
                                HessControlModel
                                  |           |
                         Hess pitch core   legacy delegate
                                  |        roll/yaw/throttle
                                  +-----------+
                                              v
                                        ControlOutput
                                              |
                             existing safety/envelope/conflict
                                              |
                                  existing lease + permit
                                              |
                                  existing controlled gateway
                                              |
                                       independent readback
```

The new deep module has one external seam: a stateful control model consumes the held standard
guidance, semantic snapshot, and explicit timestep, then returns the existing `ControlOutput`.
Delay queues, filters, neuromuscular state, remnant RNG, provenance, unit conversion, and delegation
are implementation details behind that interface.

## Guidance contract and target hold

`FlightGuidanceCommand` remains the single aircraft-independent cognitive-control target. It gains
backward-compatible provenance and validity fields:

- `command_id`: also serves as the stable intent identifier.
- `phase`: mission/cognitive phase string when known.
- `source`: cognition/mission source label.
- `created_at`: UTC creation time.
- `simulator_time_s`: simulator time at creation when available.
- `valid_for_s`: maximum simulator-time or snapshot-wall-time age.
- `aircraft_id` and `aircraft_identity_token`: identity binding when available.
- `valid`: explicit invalidation flag.
- existing semantic targets and rule/SOP provenance remain unchanged.

`CognitiveTargetHold.step(snapshot, new_command)` performs update and retrieval in one operation.
When `new_command` is absent it returns the last valid target. It rejects rather than silently
neutralizes when any invariant fails:

- no target has ever been established;
- snapshot or required guidance state is stale;
- target validity is false or expired;
- aircraft ID or identity token changes;
- simulator time regresses;
- snapshot sequence regresses or duplicates;
- a caller-provided current mission phase disagrees with the held target phase.

`reset()` explicitly discards the target on emergency stop, control-mode change, or controller
reset. A normal mission phase change replaces the target; it does not reset Hess dynamics.

## Hess mathematical core

The following source structures are reused without simplifying the model to proportional control:

- fixed FIFO `SampleDelay` for `tau0` and `tau1`;
- `ErrorRateEstimator` with backward or filtered derivative;
- `SigmaStrategy` hard/logistic error/trend blending;
- `ProprioceptiveFeedback` (`Yf`);
- `PilotInternalModel` (`Ym`);
- `PilotRemnantModel` with a seeded coloured process;
- second-order unity-gain `NeuromuscularModel` (`Ypn`);
- the Hess central/local loop ordering from `HessPilot`.

The target project does not carry SciPy in its portable lock/wheelhouse. The neuromuscular module
therefore uses an equivalent deterministic discrete second-order realization implemented with the
already-required NumPy, rather than adding an unshipped dependency. Its stability and unity
steady-state gain are regression-tested.

The model is stateful. `reset(dt_s)` initializes dynamics once for a run or an explicit lifecycle
event. `step(error_deg, dt_s)` requires the same fixed timestep and never calls a clock itself.

## Guidance-to-Hess reference adapter

The current source Hess implementation is pitch-only. The adapter requires `target.pitch_deg` and
the semantic `attitude.pitch_deg` signal, both in degrees. The tracking error is
`target_pitch_deg - actual_pitch_deg`. No DataRef is visible to the adapter.

Altitude, airspeed, route, and mission-phase decisions remain upstream. Existing mission guidance
already produces a target pitch from those semantic objectives. The Hess module does not select
altitude, heading, waypoint, phase, go-around, or return-to-base decisions.

The source Hess output is modeled pilot force, not an XPC ratio. Mapping is explicit:

```text
pilot_force_N
  -> configured deadzone_N
  -> pitch_sign * pitch_gain_ratio_per_N
  -> configured pitch_bias
  -> configured pitch rate limit
  -> configured pitch_limit
  -> ControlOutput.pitch
```

`pitch_gain_ratio_per_N` and `pitch_sign` remain required calibration inputs. The source project
contains no calibrated values, so the shipped Hess manifest keeps them null. Selecting Hess without
explicit values fails closed. Tests use clearly labeled fixture calibration values; production
configuration does not copy them.

## Mixed-axis behavior

The Hess adapter replaces only pitch. A configured legacy delegate calculates roll, yaw, and
throttle through the existing path. The returned output is:

```text
pitch    = mapped Hess output
roll     = legacy delegate roll
yaw      = legacy delegate yaw
throttle = legacy delegate throttle
```

Metadata records both controller identities, the intent and mission phase, target/actual/error,
raw and post-limit Hess values, Hess internal state, config hash, profile ID/version, and explicit
axis ownership. Discrete cockpit actions remain entirely outside this module.

## Controller selection

Existing `legacy` behavior is the default. The control-model factory/registry supports:

- `legacy`: existing controller only;
- `hess`: Hess pitch plus legacy roll/yaw/throttle;
- `shadow_compare`: compute both outputs and emit comparison telemetry, but expose no simulator
  writer and record `simulator_writes = 0`.

Shadow runtime selection uses the existing project control-model identity/version fields. Full
mission accepts the selected controller through constructor injection while retaining the legacy
controller as its default, so current G12/G13/G14 scripts and tests do not silently switch control
law. A later live Hess selection remains blocked until calibration and staged validation update the
corresponding configuration status.

## Timing and reset lifecycle

The runtime or mission executor supplies `dt_s`; the Hess core never uses `time.time()`.
The first control step initializes a fixed timestep, and subsequent steps must match within a small
floating-point tolerance. Timestep discontinuity fails closed and resets the core for a future
explicit restart.

Reset occurs on initial construction, explicit reset, aircraft identity change, simulator-time
discontinuity, control-mode switch, or emergency stop. Guidance replacement and ordinary phase
changes do not reset dynamic state.

## Safety and write containment

The Hess package may import only core types, configuration helpers, and NumPy. It must not import
`simulator`, `xpc`, `flight_control`, `ground_control`, sockets, or gateway types. A static unit test
enforces this restriction.

Standard Pydantic `ControlOutput` validation rejects non-finite and out-of-range values before an
output can reach the downstream safety path. The existing shadow `SafetySupervisor`, full-mission
snapshot checks, autopilot/manual-input conflict checks, flight envelope, lease, one-use permit,
controlled gateway, and independent readback are not bypassed.

No live executor command, scene setup, DREF/CTRL/COMM/POSI write, or override release is run during
this work.

## Configuration and provenance

Hess configuration uses strict Pydantic models (`extra="forbid"`) and finite/range validation. The
YAML manifest contains:

- controller ID/version and source implementation/license;
- fixed-step and model parameters copied from the source Hess configuration;
- parameter source classification (`paper_defined`, `document_recommended`, or
  `engineering_initialization`);
- expert/novice endpoint multipliers copied without changing values;
- explicit null X-Plane pitch calibration;
- validation status `offline_shadow_only_uncalibrated`.

The normalized configuration is hashed. The run manifest and control telemetry record controller
version, configuration hash, pilot-profile ID/version, and source command ID.

## Telemetry

Existing JSONL telemetry is extended; no isolated logger is created. A Hess control event contains:

- cognitive intent ID, phase, rule/SOP source, target freshness;
- target pitch, actual pitch, pitch error, and fixed timestep;
- error rate, delayed error rate, sigma, error/trend controls, central delayed output;
- neuromuscular input/output, local feedback, internal model output, deterministic output, remnant,
  total raw pilot output, mapped and final pitch;
- legacy roll/yaw/throttle output;
- controller/profile/version/hash provenance;
- the existing downstream safety decision and, where a controlled executor is used later, existing
  command/readback audit.

## Test strategy

Tests are written first and observed failing before implementation. They cover:

1. Guidance reaches Hess unchanged and its error is observable.
2. The hold retains a valid target across empty cognition ticks.
3. A new target replaces an old target without resetting Hess state.
4. Delay/neuromuscular state persists across steps.
5. Hess and mapped outputs are finite.
6. The adapter returns standard `ControlOutput` and delegates unsupported axes.
7. Hess source has no XPC/gateway/network imports.
8. Shadow comparison records two outputs and zero simulator writes.
9. Non-finite/unmapped/out-of-envelope output fails closed.
10. Stale snapshots, expired guidance, identity changes, and time regression fail closed.
11. Existing autopilot/manual conflict protection remains effective.
12. Legacy PID behavior and default selection remain unchanged.
13. Discrete actions do not call Hess.
14. Fixed profile, seed, target, state, and timestep are deterministic.
15. An offline fixture integration emits cognitive intent, Hess reference/output, and safety
    decision telemetry with zero writes.
16. A pitch step response follows the configured test-only sign convention.

Final verification runs Ruff, mypy, the complete pytest suite, and the fixture shadow CLI. Python
environment limitations are reported accurately if the exact supported interpreter cannot be
provisioned.

## Explicit non-goals and remaining calibration boundary

- No Hess roll, yaw, or throttle model is invented.
- No force-to-XPC gain or sign is invented.
- No live X-Plane validation is performed.
- No G12/G13/G14 status or historical evidence is edited.
- No cognitive, SOP, mission, C172 adapter, DataRef, XPC packet, permit, or discrete-action subsystem
  is replaced.
- Expert/novice values remain engineering initializations pending human-in-the-loop identification.

