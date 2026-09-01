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

Use `--source xpc` only while X-Plane 11 and XPlaneConnect are running. It remains
read-only.

See `docs/handoff/DEVICE_HANDOFF.md` for deployment, interfaces, safety boundaries,
test status and continued-development guidance.
