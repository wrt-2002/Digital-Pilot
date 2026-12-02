# Digital Pilot

Python 3.11 research prototype of a modular, traceable QN-ACTR-inspired digital pilot.
It includes read-only shadow operation, controlled ground-test writers, staged flight
test executors, a CYKF runway 08 C172SP mission state machine, production-rule tracing,
workload estimation and JSONL audit evidence.

Shadow operation is structurally read-only. Ground and flight writes exist only in
separate composition roots protected by authority state machines, scoped one-use
permits, readback, audit and emergency release. This is not certified flight software,
an operational autopilot, or evidence of airworthiness.

## Quick start

```powershell
.\scripts\bootstrap_windows.ps1
. .\scripts\activate_environment.ps1
python -m digital_pilot.cli env-check
python -m digital_pilot.cli run-shadow --source fixture
python -m pytest
```

The legacy PID remains the default. The pitch-only Hess pilot can be evaluated offline after
supplying an explicit test calibration; the repository intentionally ships without an X-Plane
force-to-inceptor gain or sign:

```powershell
python -m digital_pilot.cli run-shadow --source fixture --control-model hess `
  --hess-pitch-gain-ratio-per-n 0.1 --hess-pitch-sign 1
python -m digital_pilot.cli run-shadow --source fixture --control-model shadow_compare `
  --hess-pitch-gain-ratio-per-n 0.1 --hess-pitch-sign 1
```

These commands use the read-only shadow composition root and report `simulator_writes: 0`.
The numeric calibration shown is a test value, not an identified C172 control mapping and not
permission to use Hess for live control. See
`docs/architecture/hess_control_integration.md` for architecture, provenance, and validation limits.

The staged G12-G14 runner can now compose the full SOP/QN-ACTR/Hess/X-Plane feedback loop.
Live use remains fail-closed and requires an identified simulator mapping, a calibration ID,
the normal RUN_ID-bound flight authorization, the local `ARM <RUN_ID>` confirmation, and all
existing staged scene/prerequisite gates. Validate the composition without simulator writes first:

Hess `1.3.0` defaults to the reviewed legacy pitch loop plus a phase-scheduled Hess residual.
The residual authority ramps smoothly and is capped at 5% to 15% by phase; Hess and legacy share
one filtered pitch reference, and the final combined pitch command has unified amplitude, rate and
acceleration limits. Use `--hess-composition direct` only for an explicitly reviewed comparison
run.

```powershell
python scripts/run_g12_g14_strict.py --dry-run --run-id DRY-RUN-ID `
  --control-model hess --hess-pitch-gain-ratio-per-n <identified-gain> `
  --hess-pitch-sign <identified-sign> --hess-pitch-limit <reviewed-limit> `
  --hess-pitch-rate-limit-per-s <reviewed-rate> `
  --hess-calibration-id <calibration-record-id> --approve-hess-live-test
```

Do not substitute the README's earlier `0.1` shadow example for an identified live mapping.

After staged G12 and both G13 cases have passed, the uninterrupted simulator-only mission is
run as G14. It covers take-off roll, rotation, climb, level-off, cruise, rectangular return,
descent, approach, flare, touchdown, rollout, stop and shutdown:

```powershell
python scripts/run_g12_g14_strict.py --execute-stage G14 --run-id <new-run-id> `
  --g12-run <passed-g12-run> --g13-landing-run <passed-g13-landing-run> `
  --g13-go-around-run <passed-g13-go-around-run> --control-model hess `
  --hess-pitch-gain-ratio-per-n <identified-gain> --hess-pitch-sign <identified-sign> `
  --hess-pitch-limit <reviewed-limit> --hess-pitch-rate-limit-per-s <reviewed-rate> `
  --hess-calibration-id <calibration-record-id> --approve-hess-live-test
```

Each controlled run now writes `reports/control_metrics.json`,
`reports/control_metrics.md` and `reports/control_timeseries.csv`. These contain phase duration,
pitch/roll/heading/airspeed/altitude tracking errors, command RMS and slew, saturation, workload,
configured envelope checks and full-flow coverage. Existing immutable audits can be analyzed
without simulator writes:

```powershell
python scripts/analyze_mission_metrics.py --run-id <run-id> --stage G12
```

Before creating a new calibration record, replay an existing immutable audit against candidate
Hess gain scales. This checks force saturation only and does not claim closed-loop effectiveness:

```powershell
python scripts/replay_hess_calibration.py `
  --audit test-results/runs/<run-id>/evidence/telemetry/G12/mission_audit.jsonl `
  --output test-results/runs/<run-id>/reports/hess_replay_calibration.json
```

New metrics distinguish unconstrained and limited Hess force, report the longest continuous
limit interval and mark the calibration `NEEDS_RECALIBRATION` when limit share exceeds 10% or a
continuous interval exceeds one second.

Use `--source xpc` only while X-Plane 11 and XPlaneConnect are running. It remains
read-only.

## Behavior recordings

Shadow runs, controlled ground and mission stages, and roll/navigation experiments write
`behavior/<capture-id>/` under their run directory. Each capture has a versioned `events.jsonl`,
a `manifest.json`, a `summary.json`, and four UTF-8 CSVs for task intervals, discrete actions,
continuous controls, and cognition. The capture ID separates repeated invocations under the
same run ID. Use the original event sequence and causal IDs to join decision, action, and
sample records.

Event time uses the monotonic clock, anchored to UTC in the manifest. Simulator times identify
the latest sampled frame, and active simulator durations are calculated within a clock segment.
Timed perception also carries its own logical clock. The CSVs leave unavailable times blank.
Continuous commands record simulator readbacks already present in the runner. A send timestamp
identifies a successful local socket send and the readback is recorded separately.

The summary reports recording status independently of the flight result. Buffer overflow and
writer errors leave the flight path running, and a capture missing its summary or run-end event
is incomplete. After the run has stopped, rebuild the CSVs from the available raw events.

```powershell
python -m digital_pilot.cli export-behavior --capture <run-dir>/behavior/<capture-id>
```

For new model components, use `behavior.span` for observable intervals and `behavior.point` for
instantaneous changes. Attach observed sample IDs and link downstream actions to the relevant
decision. Keep event payloads stable and JSON-compatible so older captures remain exportable.

See `docs/handoff/DEVICE_HANDOFF.md` for deployment, interfaces, safety boundaries,
test status and continued-development guidance.
