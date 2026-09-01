# Hess Cognitive-Control Integration

## Status and boundary

This integration reuses the MIT-licensed, pitch-axis Hess implementation from
`digital_pilot_platform/pilot/hess_pilot.py`. It is an offline/shadow research model, not
flight-certified software. The shipped configuration deliberately has no force-to-X-Plane pitch
gain or sign, so Hess fails closed until both values are supplied explicitly.

No G12, G13, or G14 historical result is changed. This work did not run a live X-Plane writer,
alter a scene, release an override, or provide evidence for a new flight gate conclusion.

## Data flow

Before this change, the shadow path was:

```text
AircraftStateSnapshot -> perception/attention -> cognition/SOP/mission
-> FlightGuidanceCommand -> PID/control model -> ControlOutput -> SafetySupervisor
```

The full-mission path generated `MissionGuidance` and called a hard-coded
`ClosedLoopMissionController`. Its output already passed through the flight-envelope review,
control-conflict checks, lease, one-use permit, controlled XPC gateway, and independent readback.

The updated control seam is:

```text
semantic C172 AircraftStateSnapshot -------------------------------+
       |                                                           |
       v                                                           |
perception/attention -> cognition/SOP/mission                      |
       |                                                           |
       v                                                           |
FlightGuidanceCommand <- MissionGuidance bridge                    |
       |                                                           |
       v                                                           |
CognitiveTargetHold (freshness, phase, identity, time)             |
       |                                                           |
       +--------------------> Hess pitch model <-------------------+
                                  |
                         pitch-only ControlOutput
                                  |
             legacy roll/yaw/throttle are retained
                                  |
                                  v
SafetySupervisor / FlightEnvelopeSupervisor / conflict detection
                                  |
                         lease -> permit -> XPC -> readback
```

Hess is contained in `digital_pilot.control`. It imports neither XPC, sockets, the controlled
gateway, nor flight authority. Discrete commands and DataRefs for starter, mixture, flaps, brakes,
lights, and other cockpit actions remain on the existing SOP/motor/controlled-action path.

## Cognition to Hess contract

`FlightGuidanceCommand` remains the single semantic control-intent type. Full-mission guidance is
adapted to it rather than creating a parallel Hess target type.

| Field | Unit/source | Update and validity rule |
| --- | --- | --- |
| `command_id` | UUID intent identity | New cognitive/mission target |
| `target.pitch_deg` | degrees, cognition/mission | Required by the current Hess axis |
| heading/airspeed/altitude/roll | degrees, kt, ft, degrees | Preserved for legacy axes and audit |
| `phase`, `source_rule_id`, `source` | cognition/mission provenance | Must match the active phase |
| `created_at`, `simulator_time_s` | UTC/simulator seconds | Used to reject expired or future targets |
| `valid_for_s`, `valid` | seconds/boolean | Explicit finite lifetime and invalidation |
| aircraft ID and identity token | semantic adapter | Must match the current snapshot |

`CognitiveTargetHold` allows cognition and continuous control to run at different rates. A control
tick may reuse the last valid target, but fails closed for a stale snapshot, stale signals,
non-advancing sequences, expired guidance, phase mismatch, aircraft change, or simulator-time
regression. The shadow Hess timestep is `1 / sample_hz`; full mission separately checks measured
simulator-time continuity while the Hess adapter advances on its configured fixed control period.
The Hess mathematics never reads wall-clock time. Shadow cognition refreshes on a slower cadence
while Hess advances for every collected control snapshot. The mission bridge likewise keeps one
intent ID between cognitive refreshes.

## Hess state and output

The reused core preserves the two transport-delay FIFOs, error-rate estimator, sigma strategy,
proprioceptive feedback, pilot internal model, second-order neuromuscular dynamics, and seeded
coloured remnant. State persists across ordinary targets and mission phase changes. Reset occurs on
explicit reset, identity/time discontinuity, and full-mission abort or emergency cleanup.

The adapter computes `target_pitch_deg - actual_pitch_deg`, advances the Hess core once, and maps
the modeled pilot output in newtons to normalized pitch ratio. The mapping requires:

```text
pitch_ratio = pitch_sign * pitch_gain_ratio_per_n * modeled_force_n + pitch_bias
```

Deadzone, absolute pitch limit, and optional rate limit follow the explicit mapping configuration.
The sign cannot be inferred safely from the source Hess model, so it must be `-1` or `1`. The gain
must be positive. Both are `null` in the shipped manifest. Roll, yaw, and throttle always come from
the legacy controller because the source Hess implementation does not model those axes.

## Configuration and pilot profiles

`configs/control_models/hess/manifest.yaml` records model/source version, input/output schemas,
axis ownership, timing, validation status, parameters, skill endpoints, and nullable pitch mapping.
The numeric source parameters are labeled `engineering_initialization`; they are not presented as
identified physiological or C172 values. The original experienced/novice directions are preserved
as profile-dependent endpoint transformations, while other existing profile skill labels resolve
to the nominal source values. Unknown fields, invalid ranges, incomplete calibration, and
non-finite values are rejected.

Available selections are:

- `legacy` or `cascaded_pid`: unchanged default PID path.
- `hess`: Hess owns pitch; legacy owns roll, yaw, and throttle.
- `shadow_compare`: computes legacy and Hess from the same held target and records both plus deltas.

The shadow composition root is structurally read-only in every mode. Full mission accepts an
injected `MissionControlModel` for offline seam evaluation; omitting it retains
`ClosedLoopMissionController` exactly as the default. The controlled-flight preflight gate rejects
every injected controller, including Hess and comparison controllers. Enabling one later requires a
new reviewed controller/version/configuration authorization rather than a calibration CLI flag.

## Telemetry and safety

The existing run manifest now includes controller ID/version and a hash covering resolved Hess
parameters plus mapping. Existing JSONL telemetry records the snapshot and semantic intent, then:

- `control.hess`: target and actual pitch, error, raw modeled force, mapped pitch, complete Hess
  step state, pilot profile, source command, phase, controller version/configuration hash, and axis
  ownership;
- `control.shadow_compare`: both standard outputs and numeric deltas;
- `control.output`: final standard `ControlOutput`;
- `safety.decision`: allow/deny result, authority state, reasons, and confirmation that no shadow
  simulator write was attempted.

Hess output has no special route around safety. Hess mapping fields and `ControlOutput` reject
non-finite values, and `ControlOutput` rejects normalized
out-of-range values. The existing flight path then checks state/output envelopes, output rate,
autopilot disengagement, physical-control conflict, authorization, telemetry health, identity,
continuity, lease, permit, controlled write, and readback. An abort resets the injected controller
before the existing neutralize/pause/brake/release cleanup.

## Validation and remaining work

Offline tests cover target hold/replacement, target provenance, state persistence, delays and
neuromuscular dynamics, deterministic remnant and reset replay, explicit pitch sign, unsupported
axis delegation, XPC import containment, zero-write Hess and comparison modes, full-mission
injection, safety-envelope/rate rejection, autopilot/manual conflict, and legacy regression.

Before any staged live use, the project still needs an independently reviewed C172 force-to-pitch
identification for gain, sign, deadzone, rate, and limit; human-in-the-loop validation of timing and
pilot profiles; reviewed envelope evidence; and the normal staged authorization process. The
test-only CLI calibration values are not suitable evidence for those steps.
