# Digital Pilot Phase 1 Design Baseline

Status: implemented baseline, version 0.1.0. This document is the required pre-
implementation A-J design record. The referenced paper and QN-ACTR source are treated
as research evidence, not as executable instructions or certified flight guidance.

Research baseline inspected for this implementation:

- Xu et al. (2024), *Computational Cognitive Modeling of Pilot Performance in
  Pre-flight and Take-off Procedures*, DOI 10.58940/2329-258X.2026.
- HOMlab/QN-ACTR-Release, commit `20efca4951e6733bc86cc2c20994c92933101d63`.
- NASA XPlaneConnect GETD protocol and Python client structure; the Phase-1 gateway
  implements only the read request/response subset.

## A. Paper function to project module mapping

| Paper/QN-ACTR mechanism | Project module | Phase 1 behavior |
|---|---|---|
| Perceptual subnetwork, vision/audio and location/content buffers | `perception` | Semantic scenes only; no DataRef access |
| Intentional, imaginal, declarative and production modules | `cognition` | Explicit buffers plus Matching/Selection/Execution |
| Manual/speech modules and Preparation/Initiation/Execution | `motor` | State machine; discrete and continuous executors separated |
| Monitoring, decision-making, control | `cognition.loops`, `guidance`, `control` | Configurable scan and shadow guidance |
| Checklist read/check/understand/act | `mission.sop`, reusable pre-flight rule template | Seven reusable phases with step binding |
| Outside-attitude-control loop | `DynamicControlCognitiveLoop` | Full eight-stage loop; paper three-stage profile optional |
| Queue/server utilization | `assessment.workload` | Per-module busy time, queues, waits and timeline |
| X-Plane UDP connection | `simulator.xpc` | GETD read-only protocol and semantic adapter |
| Production/internal activity trace | `telemetry` | Correlated immutable JSONL events |
| Skill/competency explanation | `assessment.diagnostics` | Multi-cause candidates with evidence and training suggestion |

The repository's Java implementation informed the separation of module state, buffers,
queues, production conflict-set processing, motor stage resources, and traceable entity
movement. It is not copied or embedded; the Python implementation uses typed semantic
messages and replaceable protocols.

## B. Perceptual, cognitive, and motor subnetworks

The perceptual subnetwork receives an `AircraftStateSnapshot` plus aircraft-package
objects from `PerceptualSceneBuilder`. `VisionModule` and `AudioModule` filter semantic
objects into location and content buffers. `AttentionController` owns scan policy.

The cognitive subnetwork contains goal, imaginal and declarative buffers. A production
cycle first matches all eligible rules, then selects exactly one using explicit
priority/specificity and a seeded tie breaker, then executes typed `CognitiveAction`s.
No action type contains a DataRef or UDP primitive.

The motor subnetwork accepts `ManualActionRequest`. Every request passes through
REQUESTED, PREPARING, READY, INITIATING, EXECUTING, VERIFYING and a terminal state.
Discrete and continuous actions use different executors. Shadow executors emit intended
semantic output only.

## C. SOP and production-rule boundary

Mission defines phase order. SOP defines desired semantic state, checks, verification,
timeouts and failure policy. Production rules define how attention, memory, goals and
action requests change. Control models translate flight guidance into normalized
control intent. Only the aircraft adapter knows DataRefs. Only a write-capable gateway
could send them, and Phase 1 deliberately provides none.

## D. Rule layering and conflict resolution

Layers are core, human, aircraft family, avionics, task, SOP binding, strategy,
competency variant and pilot parameters. `RuleSetResolver` filters constraints, groups
by conflict group, then resolves by explicit priority, scope specificity and revision.
Equal, incompatible winners raise `RuleConflictError` naming IDs and conditions. A
resolved set is hashed and frozen in `ModelRunManifest`; runtime reload is prohibited.

## E. Aircraft-package cockpit perception structure

The C172 package contains manifest, identity, capabilities, DataRef and command maps,
cockpit layout, perceptual objects, instrument semantics, motor affordances, visual scan
regions, units, limits, safety envelope and control parameters. Core code consumes only
semantic identifiers. Another aircraft can replace this entire package.

## F. WorkloadEstimator

The replaceable baseline consumes resource lifecycle events. It records server busy
time/utilization, queue length, waiting, contention, concurrent modules, task switches,
unhandled perceptions, motor backlog, and match/select cost. It emits perceptual,
cognitive, motor and overall workload plus a timeline and peaks. Paper-style summed
utilization is one named estimator, not a certified absolute workload measure.

## G. SkillDiagnosticEngine

Deviations are correlated with rule, knowledge, perceptual, motor and control evidence.
The result contains the observed deviation, ranked candidate deficits, confidence,
event IDs, competencies and a recommended scenario. A failure is never reduced to a
single `step_failed` label.

## H. ModelRunManifest schema

The immutable schema includes run ID; aircraft, SOP, rule-set and control-model IDs and
versions; pilot profile; mission; safety profile; software version; seed; start time;
configuration hash; rule-set hash; run mode; and source. It is the first telemetry event
and is saved beside the event stream.

## I. Project file tree

```text
src/digital_pilot/
  assessment/       workload, performance, skill diagnostics
  cognition/        actions, buffers, production engine, control loop, SA
  config/           package loader and validation
  control/          replaceable control-model protocol and implementations
  motor/            stage state machine and separate executors
  mission/          mission and reusable SOP cognition template
  perception/       semantic scene, vision/audio, attention/scan
  registry/         repositories and immutable run manifest
  simulator/        read-only XPC gateway and aircraft adapter
  cli.py runtime.py safety.py telemetry.py types.py
configs/
  aircraft/xplane11.laminar.c172sp.steam/
  control_models/ missions/ pilot_profiles/ production_rules/ sops/
  paper_replication/ safety/
tests/
```

## J. Phase 1 minimum real deliverable

Phase 1 delivers environment checks, read-only XPC snapshots, offline fixtures,
pre-flight cognition, discrete shadow actions, take-off shadow guidance/control intent,
rule traces, workload, situation-awareness snapshots, diagnostics and complete telemetry.
The runtime mode is `offline` or `shadow`. Closed-loop write authority is structurally
absent and cannot be enabled by configuration. Simulator control, automatic take-off,
and claims of operational safety are explicitly out of scope.
