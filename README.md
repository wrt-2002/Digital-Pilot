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

Use `--source xpc` only while X-Plane 11 and XPlaneConnect are running. It remains
read-only.

See `docs/handoff/DEVICE_HANDOFF.md` for deployment, interfaces, safety boundaries,
test status and continued-development guidance.
