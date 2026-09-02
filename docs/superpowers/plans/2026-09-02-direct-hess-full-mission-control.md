# Direct Hess Full-Mission Pitch Control Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an explicit full-mission direct-Hess pitch policy and a read-only workflow that derives evidence-hashed, offline-only candidate calibration records from mission audit logs.

**Architecture:** Extend the existing `HessMissionController` policy seam; do not create a second mission executor or write path. Add a strict calibration artifact model and a focused offline analyzer/CLI, then make the strict live runner require an identity-matching `approved_for_simulator_live` record before authority creation.

**Tech Stack:** Python 3.11, Pydantic 2, NumPy, PyYAML, pytest, Ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-09-02-direct-hess-full-mission-control-design.md`

## Global Constraints

- Existing `legacy` and Hess `residual` behavior remains backward compatible; `residual` is the default Hess composition.
- Direct Hess owns only pitch; legacy always owns roll, yaw, and throttle.
- Discrete SOP operations and brakes never pass through Hess.
- `candidate_offline_only` calibration records may be used only by offline/shadow analysis and must never create live authority.
- Live direct-Hess control requires an identity-matching `approved_for_simulator_live` record and the existing explicit operator approval/arming gates.
- No code in the Hess or calibration-analysis packages may import XPC, sockets, or controlled-write gateways.
- Do not claim formal G12/G13/G14 PASS, human validity, airworthiness, or real-aircraft capability.

---

### Task 1: Explicit Hess pitch-composition policy

**Files:**
- Modify: `src/digital_pilot/control/mission.py`
- Modify: `tests/test_full_mission.py`

**Interfaces:**
- Produces: `HessPitchComposition = Literal["residual", "direct"]`
- Produces: `HessMissionController(..., pitch_composition: HessPitchComposition = "residual", hess_residual_limit: float = 0.05)`
- Preserves: `HessMissionController.compute(...) -> ControlOutput`

- [ ] **Step 1: Write failing composition tests**

Add tests that construct the controller with `pitch_composition="direct"` and `"residual"`:

```python
def test_direct_hess_owns_pitch_and_delegates_other_axes() -> None:
    controller = _hess_mission_controller(pitch_composition="direct")
    output = controller.compute(_guidance(), _snapshot(), 0.1)
    assert output.pitch == pytest.approx(output.metadata["mapped_hess_pitch"])
    assert output.roll == pytest.approx(output.metadata["legacy_roll"])
    assert output.yaw == pytest.approx(output.metadata["legacy_yaw"])
    assert output.throttle == pytest.approx(output.metadata["legacy_throttle"])
    assert output.metadata["pitch_composition"] == "direct"


def test_residual_hess_remains_default() -> None:
    controller = _hess_mission_controller()
    output = controller.compute(_guidance(), _snapshot(), 0.1)
    assert output.metadata["pitch_composition"] == "residual"
    assert output.pitch == pytest.approx(
        output.metadata["legacy_pitch"] + output.metadata["hess_pitch_contribution"]
    )


def test_unknown_hess_pitch_composition_is_rejected() -> None:
    with pytest.raises(ValueError, match="pitch composition"):
        _hess_mission_controller(pitch_composition="unknown")  # type: ignore[arg-type]
```

- [ ] **Step 2: Run tests and confirm the new API fails**

Run:

```powershell
python -m pytest tests/test_full_mission.py -k "direct_hess_owns or residual_hess_remains or unknown_hess_pitch" -q
```

Expected: failures because `pitch_composition` and the normalized metadata keys do not exist.

- [ ] **Step 3: Implement the explicit policy**

Replace `legacy_pitch_feedforward` with:

```python
HessPitchComposition = Literal["residual", "direct"]


def __init__(..., pitch_composition: HessPitchComposition = "residual", ...) -> None:
    if pitch_composition not in {"residual", "direct"}:
        raise ValueError("Unknown Hess pitch composition")
    self.pitch_composition = pitch_composition
```

In `compute`, always calculate the legacy delegate and mapped Hess output, then select:

```python
mapped_hess_pitch = output.pitch
hess_pitch_contribution = mapped_hess_pitch
if self.pitch_composition == "residual":
    hess_pitch_contribution = max(
        -self.hess_residual_limit,
        min(self.hess_residual_limit, mapped_hess_pitch),
    )
    final_pitch = max(
        self.config.pitch_controller.minimum,
        min(self.config.pitch_controller.maximum, legacy_output.pitch + hess_pitch_contribution),
    )
else:
    final_pitch = max(
        self.config.pitch_controller.minimum,
        min(self.config.pitch_controller.maximum, mapped_hess_pitch),
    )
```

Normalize metadata to `pitch_composition`, `mapped_hess_pitch`, `legacy_pitch`,
`hess_pitch_contribution`, `final_pitch_command`, `legacy_roll`, `legacy_yaw`, and
`legacy_throttle`.

- [ ] **Step 4: Update old tests and run the focused suite**

Replace helper uses of `legacy_pitch_feedforward=True` with `pitch_composition="residual"` and
direct uses with `pitch_composition="direct"`.

Run:

```powershell
python -m pytest tests/test_full_mission.py tests/test_hess_integration.py -q
```

Expected: all tests pass.

- [ ] **Step 5: Commit Task 1**

```powershell
git add src/digital_pilot/control/mission.py tests/test_full_mission.py tests/test_hess_integration.py
git commit -m "refactor: make Hess pitch composition explicit"
```

---

### Task 2: Versioned Hess calibration records

**Files:**
- Create: `src/digital_pilot/control/hess_calibration.py`
- Create: `tests/test_hess_calibration.py`
- Modify: `src/digital_pilot/control/__init__.py`

**Interfaces:**
- Produces: `HessCalibrationStatus = Literal["candidate_offline_only", "approved_for_simulator_live"]`
- Produces: `HessCalibrationRecord.load(path: Path) -> HessCalibrationRecord`
- Produces: `HessCalibrationRecord.mapping -> HessPitchMapping`
- Produces: `HessCalibrationRecord.live_approved_for(aircraft_id: str, simulator_identity: str, plugin_identity: str) -> bool`

- [ ] **Step 1: Write strict-model tests**

Create tests for a minimal candidate record, unknown fields, bad evidence hashes, and live approval:

```python
def test_candidate_record_is_never_live_ready(tmp_path: Path) -> None:
    record = HessCalibrationRecord.model_validate(_candidate_payload())
    assert record.mapping.calibrated
    assert not record.live_approved_for(
        "xplane11.laminar.c172sp.steam", "xplane11", "xpc-1.2.1"
    )


def test_approved_record_requires_reviewer_and_matching_identity() -> None:
    payload = _candidate_payload() | {
        "status": "approved_for_simulator_live",
        "reviewer": "local_project_operator",
        "reviewed_at": "2026-09-02T00:00:00Z",
    }
    record = HessCalibrationRecord.model_validate(payload)
    assert record.live_approved_for(
        "xplane11.laminar.c172sp.steam", "xplane11", "xpc-1.2.1"
    )
    assert not record.live_approved_for(
        "other.aircraft", "xplane11", "xpc-1.2.1"
    )
```

- [ ] **Step 2: Run the new tests and confirm import failure**

Run:

```powershell
python -m pytest tests/test_hess_calibration.py -q
```

Expected: collection fails because `digital_pilot.control.hess_calibration` does not exist.

- [ ] **Step 3: Implement the record model**

Use frozen strict Pydantic models. Required fields are:

```python
class HessCalibrationRecord(FrozenModel):
    schema_version: Literal["1.0"]
    calibration_id: str = Field(min_length=1)
    aircraft_id: str = Field(min_length=1)
    simulator_identity: str = Field(min_length=1)
    plugin_identity: str = Field(min_length=1)
    source_run_ids: tuple[str, ...] = Field(min_length=1)
    evidence_sha256: dict[str, str]
    sample_rate_hz: float = Field(gt=0.0)
    analyzed_phases: tuple[str, ...] = Field(min_length=1)
    mapping: HessPitchMapping
    gain_min_ratio_per_n: float = Field(gt=0.0)
    gain_max_ratio_per_n: float = Field(gt=0.0)
    fit_metrics: dict[str, float]
    method_version: str = Field(min_length=1)
    created_at: datetime
    status: HessCalibrationStatus
    reviewer: str | None = None
    reviewed_at: datetime | None = None
```

Validators enforce 64 lowercase hex characters per evidence hash, `gain_min <= selected gain <=
gain_max`, complete mapping, finite metrics, and reviewer/review time only for live-approved status.
`load` accepts YAML or JSON and validates with `extra="forbid"` inherited from `FrozenModel`.

- [ ] **Step 4: Run model tests and type checks**

```powershell
python -m pytest tests/test_hess_calibration.py -q
python -m mypy src/digital_pilot/control/hess_calibration.py
```

Expected: both commands pass.

- [ ] **Step 5: Commit Task 2**

```powershell
git add src/digital_pilot/control/hess_calibration.py src/digital_pilot/control/__init__.py tests/test_hess_calibration.py
git commit -m "feat: add Hess calibration records"
```

---

### Task 3: Strict-runner policy and live calibration gate

**Files:**
- Modify: `scripts/run_g12_g14_strict.py`
- Modify: `tests/test_hess_integration.py`
- Modify: `tests/test_full_mission.py`

**Interfaces:**
- Consumes: `HessCalibrationRecord.load(path)` from Task 2
- Produces CLI: `--hess-pitch-composition residual|direct`
- Produces CLI: `--hess-calibration-record PATH`
- Preserves CLI: `--hess-calibration-id` only as a consistency check against the record

- [ ] **Step 1: Write failing runner-gate tests**

Test `_build_controller` with `argparse.Namespace` fixtures:

```python
def test_runner_rejects_candidate_record_for_live(tmp_path: Path) -> None:
    path = _write_calibration(tmp_path, status="candidate_offline_only")
    args = _hess_args(
        hess_pitch_composition="direct",
        hess_calibration_record=str(path),
    )
    with pytest.raises(PermissionError, match="approved_for_simulator_live"):
        _build_controller(args, _config())


def test_runner_builds_direct_hess_from_approved_record(tmp_path: Path) -> None:
    path = _write_calibration(tmp_path, status="approved_for_simulator_live")
    controller = _build_controller(
        _hess_args(
            hess_pitch_composition="direct",
            hess_calibration_record=str(path),
        ),
        _config(),
    )
    assert controller is not None
    assert controller.pitch_composition == "direct"
    assert controller.live_write_ready
```

- [ ] **Step 2: Verify tests fail at the missing CLI/record gate**

```powershell
python -m pytest tests/test_hess_integration.py tests/test_full_mission.py -k "candidate_record_for_live or builds_direct_hess" -q
```

Expected: failures because `_build_controller` does not load a record or pass an explicit policy.

- [ ] **Step 3: Implement runner arguments and validation**

Add:

```python
value.add_argument(
    "--hess-pitch-composition",
    choices=("residual", "direct"),
    default="residual",
)
value.add_argument("--hess-calibration-record", type=Path)
```

Reject Hess-only options with legacy. For Hess live runs, load the record, require
`approved_for_simulator_live`, match aircraft/simulator/plugin identity, verify the optional ID
equals `record.calibration_id`, and construct the mapping only from `record.mapping`. Do not allow
CLI numeric mapping arguments to override an approved record.

- [ ] **Step 4: Record policy and calibration provenance in reports**

Add `pitch_composition`, calibration record path, status, ID, evidence hashes, and mapping hash to
`session.json` and `final_report.json`. Never include a user-supplied status that did not come from
the validated record.

- [ ] **Step 5: Run runner/controller tests**

```powershell
python -m pytest tests/test_hess_integration.py tests/test_full_mission.py tests/test_contract_safety.py -q
```

Expected: all tests pass.

- [ ] **Step 6: Commit Task 3**

```powershell
git add scripts/run_g12_g14_strict.py tests/test_hess_integration.py tests/test_full_mission.py tests/test_contract_safety.py
git commit -m "feat: gate direct Hess live selection"
```

---

### Task 4: Full-phase direct-Hess audit and lifecycle coverage

**Files:**
- Modify: `src/digital_pilot/control/mission.py`
- Modify: `src/digital_pilot/mission_execution.py`
- Modify: `tests/test_full_mission.py`
- Modify: `tests/test_flight_control.py`

**Interfaces:**
- Consumes: `HessMissionController.pitch_composition` from Task 1
- Preserves: `MissionAuditRecord.control: ControlOutput | None`
- Produces metadata sufficient to reconstruct controller ownership and limit activity per write

- [ ] **Step 1: Write failing all-phase and lifecycle tests**

Parameterize every continuous `MissionPhaseState` that produces control and assert direct ownership:

```python
@pytest.mark.parametrize("phase", CONTINUOUS_MISSION_PHASES)
def test_direct_hess_owns_pitch_in_every_continuous_phase(phase: MissionPhaseState) -> None:
    machine = _machine_at_phase(phase)
    controller = _hess_mission_controller(pitch_composition="direct")
    step = machine.step(_snapshot_for_phase(phase), controller, 0.1)
    assert step.control.metadata["pitch_composition"] == "direct"
    assert step.control.pitch == pytest.approx(step.control.metadata["mapped_hess_pitch"])
```

Add executor tests proving phase changes preserve Hess state, discrete actions do not add Hess
steps, and abort/release resets it.

- [ ] **Step 2: Run the lifecycle tests and confirm missing evidence**

```powershell
python -m pytest tests/test_full_mission.py -k "every_continuous_phase or preserves_hess_state or discrete_actions_do_not or abort_resets" -q
```

Expected: at least the all-phase metadata and release-reset assertions fail.

- [ ] **Step 3: Add audit metadata without a new logger**

Ensure the controller metadata includes mapped value, legacy comparison, final command, policy,
calibration ID/status, configuration hash, phase, source intent ID, and booleans for mapping limit
and rate-limit activation. Continue storing this in the existing `ControlOutput` nested in
`MissionAuditRecord`.

Call `controller.reset()` on both abort and successful controlled release. Keep discrete/brake
paths unchanged.

- [ ] **Step 4: Run full mission and flight safety tests**

```powershell
python -m pytest tests/test_full_mission.py tests/test_flight_control.py tests/test_contract_safety.py -q
```

Expected: all tests pass, including existing stale-state, conflict, envelope, and release tests.

- [ ] **Step 5: Commit Task 4**

```powershell
git add src/digital_pilot/control/mission.py src/digital_pilot/mission_execution.py tests/test_full_mission.py tests/test_flight_control.py tests/test_contract_safety.py
git commit -m "test: cover direct Hess mission lifecycle"
```

---

### Task 5: Read-only offline candidate-calibration analyzer

**Files:**
- Create: `src/digital_pilot/control/hess_calibration_analysis.py`
- Create: `scripts/calibrate_hess_from_audit.py`
- Create: `tests/test_hess_calibration_analysis.py`
- Modify: `tests/test_contract_safety.py`

**Interfaces:**
- Consumes: `HessCalibrationRecord` and `HessPitchMapping` from Task 2
- Produces: `analyze_hess_candidate(paths: tuple[Path, ...], calibration_id: str, output_path: Path) -> HessCalibrationRecord`
- Produces CLI: `python scripts/calibrate_hess_from_audit.py --audit PATH [--audit PATH ...] --calibration-id ID --output PATH`

- [ ] **Step 1: Create synthetic audit fixtures and failing analyzer tests**

Build deterministic JSONL fixtures containing matched cognitive/control records with target pitch,
actual pitch, legacy pitch, phase, airspeed, altitude, vertical speed, timestep, and evidence identity.
Test deterministic output, ambiguous sign, reordered timestamps, saturation-only data, and missing
signals:

```python
def test_analyzer_writes_deterministic_offline_candidate(tmp_path: Path) -> None:
    audit = _write_eligible_audit(tmp_path)
    first = analyze_hess_candidate((audit,), "candidate-001", tmp_path / "first.yaml")
    second = analyze_hess_candidate((audit,), "candidate-001", tmp_path / "second.yaml")
    assert first.status == "candidate_offline_only"
    assert first.mapping.pitch_sign in {-1.0, 1.0}
    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_analyzer_rejects_ambiguous_sign(tmp_path: Path) -> None:
    audit = _write_ambiguous_audit(tmp_path)
    with pytest.raises(ValueError, match="sign"):
        analyze_hess_candidate((audit,), "candidate-002", tmp_path / "candidate.yaml")
```

- [ ] **Step 2: Run tests and confirm module import failure**

```powershell
python -m pytest tests/test_hess_calibration_analysis.py -q
```

Expected: collection fails because the analyzer module does not exist.

- [ ] **Step 3: Implement validation and extraction**

Read JSONL line-by-line, validate required fields and sequence/time monotonicity, hash the exact
input bytes with SHA-256, match cognitive intent records to control records by snapshot sequence,
and exclude abort/release, non-finite, saturated, discontinuous, or incompatible identity samples.
Require at least 100 eligible samples spanning at least two configured mission phases.

- [ ] **Step 4: Implement conservative candidate estimation**

Use NumPy only. Determine response direction from the robust median sign of
`legacy_pitch * delta(actual_pitch)` over eligible windows. Reject a confidence below 0.75.
Estimate a conservative gain interval from the 10th/90th percentiles of finite positive response
ratios, select the interval midpoint, clamp the proposed pitch limit to at most `0.30`, and report
sample count, exclusion count, sign confidence, response median, gain interval, and replay RMSE.

Write only a `candidate_offline_only` record with deterministic ordering and evidence hashes. The
`created_at` input is supplied explicitly by the CLI/test so repeated analysis is reproducible.

- [ ] **Step 5: Implement the CLI and prove it has no write imports**

The script parses repeated `--audit`, `--calibration-id`, `--output`, and optional `--created-at`,
calls the analyzer, then prints the validated record as JSON. Add an AST/import test ensuring the
analyzer and CLI do not import `digital_pilot.simulator.xpc`, `socket`, `flight_control`, or any
controlled gateway.

- [ ] **Step 6: Run analyzer and contract tests**

```powershell
python -m pytest tests/test_hess_calibration_analysis.py tests/test_contract_safety.py -q
python -m mypy src/digital_pilot/control/hess_calibration_analysis.py scripts/calibrate_hess_from_audit.py
```

Expected: all tests and type checks pass.

- [ ] **Step 7: Commit Task 5**

```powershell
git add src/digital_pilot/control/hess_calibration_analysis.py scripts/calibrate_hess_from_audit.py tests/test_hess_calibration_analysis.py tests/test_contract_safety.py
git commit -m "feat: derive offline Hess calibration candidates"
```

---

### Task 6: Documentation and complete verification

**Files:**
- Modify: `README.md`
- Modify: `docs/architecture/hess_control_integration.md`
- Modify: `docs/handoff/DEVICE_HANDOFF.md`
- Modify: `docs/handoff/CHATGPT_PROJECT_HANDOFF_20260901.md`

**Interfaces:**
- Documents the CLI and artifact interfaces from Tasks 1–5
- Preserves the statement that direct live Hess remains unavailable without an approved calibration

- [ ] **Step 1: Update operator documentation**

Document:

```powershell
python scripts/calibrate_hess_from_audit.py `
  --audit test-results/runs/<RUN_ID>/evidence/telemetry/G12/mission_audit.jsonl `
  --calibration-id <candidate-id> `
  --output test-results/runs/<RUN_ID>/evidence/hess/<candidate-id>.yaml
```

Document offline direct selection separately from live selection. State explicitly that generated
records are `candidate_offline_only`, cannot satisfy `--approve-hess-live-test`, and are not a
substitute for bounded simulator identification and review.

- [ ] **Step 2: Run documentation and CLI consistency checks**

```powershell
python scripts/calibrate_hess_from_audit.py --help
python scripts/run_g12_g14_strict.py --help
rg -n "candidate_offline_only|approved_for_simulator_live|hess-pitch-composition|hess-calibration-record" README.md docs scripts/run_g12_g14_strict.py
```

Expected: help shows both new arguments and documentation uses the exact implemented names.

- [ ] **Step 3: Run the full quality gate**

```powershell
python -m ruff check src tests scripts
python -m mypy src/digital_pilot
python -m pytest -q
```

Expected: Ruff reports no errors, mypy reports no issues, and pytest reports zero failures.

- [ ] **Step 4: Verify scope and worktree state**

```powershell
git diff --check
git status --short
git diff --stat
```

Expected: no whitespace errors; only files listed by this plan are part of the feature. Preserve and
do not stage unrelated pre-existing user changes.

- [ ] **Step 5: Commit Task 6**

```powershell
git add README.md docs/architecture/hess_control_integration.md docs/handoff/DEVICE_HANDOFF.md docs/handoff/CHATGPT_PROJECT_HANDOFF_20260901.md
git commit -m "docs: explain direct Hess calibration workflow"
```

- [ ] **Step 6: Final evidence review**

Read the final test output, inspect the candidate artifact created by the analyzer fixture, and
confirm that a live-runner test rejects it before authority creation. Report the exact test counts,
commits, and remaining deferred live-identification work without claiming live direct-Hess flight
readiness.
