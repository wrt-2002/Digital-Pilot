# Hess 1.3.0 development baseline

Baseline date: 2026-10-18 (Asia/Shanghai).
Annotated Git tag: `hess-v1.3.0-baseline`.
Follow-on branch: `feature/hess-roll-yaw`.

This baseline captures the existing working implementation and supporting research
artifacts before roll/yaw development. The Hess manifest version is `1.3.0`;
the Python distribution version remains `0.1.0`. These identify different components.

## Captured behavior

- Hess models pitch only; roll, yaw and throttle remain delegated to legacy control.
- The mission manifest defaults to a phase-scheduled Hess residual over legacy pitch,
  with shared filtered pitch reference, authority ramping and final command limits.
- Force saturation diagnostics, control continuity, mission telemetry and metrics,
  offline calibration replay, scene/runner changes and regression tests are captured.
- Research reports, report builders and supporting figure assets are included.
  Historical handoff documents and reports retain their original dates and conclusions.

## Baseline verification

Run from the repository root with the existing `.venv`:

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m mypy src/digital_pilot
git diff --cached --check
```

- Pytest: 194 passed.
- Ruff (source and tests): passed.
- Mypy: no issues in 47 source files. The explicit source path is required in this
  environment; the package-discovery invocation reports a missing `py.typed` marker.
- Syntax parsing: all 30 staged Python files passed, including report builders.
- Staged text and DOCX XML credential-pattern scan: no matches; local environment
  files, report QA output and Office lock files excluded.

This is a source baseline, not a new X-Plane flight-validation result. No simulator
write or new calibration was performed while establishing it. The manifest still
declares `offline_shadow_only_uncalibrated`; live mapping requires separate calibration.

## Local-only material

Existing ignored environments, credentials (`.env.local`), raw run evidence under
`test-results/runs/`, local outputs and worktrees are not part of this tag. The tracked
`test-results/LATEST_RUN.txt` remains a historical pointer to local evidence.
Report QA renders, local helper binaries and Office lock files are also ignored and
remain on disk. Rebuilding historical reports may require the original local run data
and document-generation dependencies.

The repository has no configured remote. This baseline and the follow-on branch are
local until a remote is configured and they are explicitly pushed.
