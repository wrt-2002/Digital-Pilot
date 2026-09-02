# Direct Hess Full-Mission Pitch Control Design

## Status and scope

This design adds an explicit direct-Hess pitch composition to the existing CYKF full-mission
controller. In direct mode, Hess owns the continuous pitch channel throughout the mission while
the reviewed legacy controller continues to own roll, yaw, and throttle. The design also adds an
offline candidate-calibration workflow based on recorded JSONL evidence.

The delivered candidate calibration is research evidence only. It cannot authorize live simulator
writes. Live direct-Hess control remains fail-closed until a separate bounded-identification run and
human review produce an approved calibration record.

This work does not add Hess roll, yaw, throttle, discrete cockpit control, braking, or real-aircraft
capability.

## Existing system

`HessMissionController` already combines the stateful pitch-only Hess implementation with a legacy
mission controller. The live runner currently constructs it with `legacy_pitch_feedforward=True`,
which produces a bounded Hess residual over the legacy pitch output. Roll, yaw, and throttle are
delegated to the legacy controller.

Hess requires an explicit force-to-inceptor mapping:

```text
pitch_ratio = pitch_sign * pitch_gain_ratio_per_n * modeled_force_n + pitch_bias
```

The repository intentionally ships without an identified gain or sign. Existing live gates require
a calibration ID, a complete mapping, and explicit live approval.

## Selected approach

Extend `HessMissionController` with an explicit pitch-composition policy rather than creating a
parallel controller or modifying the mission executor.

The policy has two values:

- `residual`: preserve the current behavior of legacy pitch feedforward plus a bounded Hess
  residual.
- `direct`: use mapped Hess output as the entire pitch command.

The existing residual behavior remains the default so existing commands, tests, and recorded
procedures do not silently change.

## Controller behavior

For each continuous control step, both policies evaluate the existing legacy delegate because its
roll, yaw, and throttle outputs are still required.

In direct mode the output is:

```text
pitch    = mapped_hess_pitch
roll     = legacy_output.roll
yaw      = legacy_output.yaw
throttle = legacy_output.throttle
```

The Hess pitch command remains subject to its configured mapping deadband, bias, absolute limit,
and rate limit, followed by the existing mission pitch envelope and controlled-flight gateway
checks. Direct mode does not bypass control conflict, autopilot, stale state, time continuity,
identity, telemetry, lease, permit, readback, or emergency-release gates.

Direct mode applies to every mission phase that emits continuous control, including ground phases.
Discrete SOP actions, commands, DataRefs, flaps, lights, ignition, mixture, fuel, and brakes remain
outside Hess and continue through their existing authority-controlled paths.

Normal intent or mission-phase changes preserve Hess delay, neuromuscular, internal-model, and
residual states. Hess resets only on explicit reset, rejected time/identity continuity, mission
abort, emergency stop, or controlled release.

## Configuration and CLI

Add an explicit composition selection to the strict flight runner:

```text
--hess-pitch-composition residual|direct
```

The default is `residual`. Supplying this option with `--control-model legacy` is rejected as an
invalid combination.

The run session and final report record:

- control model and version;
- pitch-composition policy;
- Hess calibration ID and calibration status;
- normalized mapping and configuration hash;
- live approval state.

Direct live execution retains all existing Hess arguments and additionally requires a calibration
record whose status is explicitly live-approved. A string calibration ID alone is not sufficient.

## Calibration records

Introduce a strict, versioned calibration-record model and YAML/JSON artifact. A record contains:

- schema version, calibration ID, aircraft ID, simulator and plugin identity;
- source run IDs and immutable evidence hashes;
- sample rate and analyzed mission phases;
- candidate pitch sign, gain range, selected gain, bias, limit, and rate limit;
- fit and validation metrics;
- creation time, method version, and deterministic tool configuration;
- status: `candidate_offline_only` or `approved_for_simulator_live`;
- reviewer identity and review time when approved.

The repository workflow implemented by this change creates only `candidate_offline_only` records.
No CLI option automatically promotes them. A later, separately reviewed bounded-identification
workflow is required to produce `approved_for_simulator_live`.

Candidate artifacts are written under the run evidence tree and are not added to the shipped Hess
manifest automatically.

## Offline candidate-calibration tool

Add a read-only command that accepts one or more existing mission audit JSONL files and an output
run ID. It performs no XPlaneConnect operations.

The tool:

1. validates run identity, configuration hashes, timestamps, sequence ordering, and required
   semantic signals;
2. extracts matched target pitch, actual pitch, legacy pitch command, airspeed, altitude, vertical
   speed, phase, and timestep series;
3. rejects insufficient excitation, discontinuities, abort cleanup windows, saturated samples, and
   records with incompatible aircraft or configuration identity;
4. estimates candidate sign from response direction and a conservative gain range from eligible
   response windows;
5. evaluates the candidate by replaying the direct-Hess controller offline against the recorded
   intent and snapshot sequence;
6. writes metrics, exclusions, warnings, plots/data tables where available, evidence hashes, and a
   `candidate_offline_only` calibration record.

Recorded legacy flights cannot uniquely identify a physiological Hess model or prove closed-loop
stability. The tool therefore reports an engineering candidate and uncertainty, not a validated
pilot or live-ready controller.

If the evidence cannot determine sign or a bounded gain range, the command fails without emitting
a usable candidate mapping.

## Audit and observability

Each Hess mission control record includes:

- pitch-composition policy;
- target and actual pitch;
- Hess tracking error and modeled force;
- mapped Hess pitch before and after limits;
- legacy pitch comparison output;
- final pitch command;
- roll, yaw, and throttle delegation metadata;
- Hess state summary, calibration ID/status, config hash, phase, and source intent ID;
- limit or rate-limit activation.

The normal mission audit remains the authoritative write/readback log. No second network or write
path is introduced.

## Failure handling

Construction fails closed for an unknown policy, incomplete mapping, non-finite values, missing
candidate provenance, or mismatched aircraft/config identity.

Offline and shadow evaluation may use a `candidate_offline_only` record. Any live controlled-flight
attempt with that status is rejected before authority creation and before simulator writes.

Runtime non-finite output, envelope breach, rate breach, telemetry failure, time discontinuity,
autopilot engagement, physical control conflict, or readback mismatch follows the existing abort
path: reset controller state, neutralize controls, apply the stage-appropriate safe action, revoke
the lease, and write the audit release event.

## Testing

Unit and integration tests cover:

1. direct composition uses Hess pitch and legacy roll/yaw/throttle;
2. residual composition retains the current numerical behavior;
3. direct composition applies in every continuous mission phase;
4. discrete actions and brakes never invoke Hess;
5. Hess state persists across normal phase changes and resets on abort/release;
6. candidate records are accepted for offline replay but rejected for live authority;
7. only approved, identity-matching calibration records satisfy the live preflight type check;
8. candidate generation rejects missing signals, bad hashes, reordered time, insufficient
   excitation, saturation-only data, and ambiguous sign;
9. output limit, rate limit, mission envelope, conflict, stale-state, and emergency-release gates
   still fail closed;
10. audit records identify direct composition and preserve target/readback traceability;
11. legacy and residual runner behavior remains backward compatible;
12. the existing full offline quality gate passes.

## Acceptance criteria

- A dry-run or shadow run can select direct Hess using a candidate calibration record and emits
  complete direct-composition telemetry with zero simulator writes.
- Direct composition demonstrably uses Hess for pitch in all continuous phases while delegating the
  other axes to legacy control.
- The offline tool produces a deterministic, evidence-hashed candidate record from eligible logs
  or fails with a specific reason.
- A candidate record cannot create live flight authority.
- Existing legacy and residual workflows retain their defaults and test results.
- No claim of live calibration, formal G12/G13/G14 PASS, human validity, or airworthiness is made.

## Deferred work

- bounded simulator excitation and calibration approval workflow;
- formal stability and envelope validation for direct Hess;
- live G12/G13/G14 direct-Hess testing;
- Hess models for roll, yaw, or throttle;
- any real-aircraft use.
