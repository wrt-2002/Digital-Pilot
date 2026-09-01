# Hess Cognitive-Control Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reuse the existing pitch-axis Hess pilot behind the project's standard guidance/control seam while preserving legacy axes, safety, XPC containment, and zero-write shadow operation.

**Architecture:** A strict `CognitiveTargetHold` owns target freshness and identity invariants. A vendored MIT Hess core retains its delays, dynamic state, neuromuscular model, internal model, and seeded remnant; a project-native adapter maps semantic pitch error to a standard `ControlOutput` while delegating roll/yaw/throttle to legacy control. Shadow and full-mission composition roots select controllers without changing the downstream writer.

**Tech Stack:** Python 3.11+, Pydantic 2, NumPy, PyYAML, pytest, Ruff, mypy

**Spec:** `docs/superpowers/specs/2026-09-01-hess-cognitive-control-integration-design.md`

## Global Constraints

- No live X-Plane write, scene setup, override release, or `--execute-*` command may run.
- The source Hess implementation is MIT licensed and must be reused, attributed, and not reduced to proportional control.
- Hess owns pitch only; legacy control continues to own roll, yaw, and throttle.
- `pitch_gain_ratio_per_n` and `pitch_sign` remain unset in shipped configuration and fail closed until explicitly calibrated.
- Existing QN-ACTR, SOP, production, mission, C172 adapter, DataRef, safety, permit, gateway, readback, discrete-action, and historical gate records remain intact.
- Existing legacy PID behavior remains the default.
- Every new model/config rejects unknown fields and non-finite values.
- All controller timesteps come from the caller; model code must not read wall-clock time.

---

### Task 1: Guidance validity contract and cognitive target hold

**Files:**
- Modify: `src/digital_pilot/types.py`
- Create: `src/digital_pilot/control/guidance.py`
- Modify: `src/digital_pilot/control/__init__.py`
- Test: `tests/test_hess_control.py`

**Interfaces:**
- Consumes: `AircraftStateSnapshot`, optional `FlightGuidanceCommand`, optional current phase.
- Produces: `CognitiveTargetHold.step(snapshot, new_command=None, current_phase=None) -> FlightGuidanceCommand`; `reset() -> None`.

- [ ] **Step 1: Write failing guidance-hold tests**

```python
def test_cognitive_target_is_held_and_replaced() -> None:
    hold = CognitiveTargetHold()
    first = command("intent-a", pitch=5.0, simulator_time_s=10.0)
    assert hold.step(snapshot(1, 10.0), first).command_id == "intent-a"
    assert hold.step(snapshot(2, 10.1)).command_id == "intent-a"
    second = command("intent-b", pitch=2.0, simulator_time_s=10.2)
    assert hold.step(snapshot(3, 10.2), second).command_id == "intent-b"

@pytest.mark.parametrize("case", ["stale", "expired", "identity", "time_regression", "phase"])
def test_cognitive_target_hold_fails_closed(case: str) -> None:
    # Build one valid held target, then mutate only the named invariant.
    with pytest.raises(GuidanceValidityError):
        exercise_invalid_case(case)
```

- [ ] **Step 2: Run the focused tests and verify expected import/contract failures**

Run: `python -m pytest tests/test_hess_control.py -q`

Expected: FAIL because `CognitiveTargetHold` and the new provenance fields do not exist.

- [ ] **Step 3: Extend `FlightGuidanceCommand` compatibly**

Add UTC `created_at`, optional simulator time/phase/aircraft identity, `source`, positive
`valid_for_s`, and `valid`. Preserve all existing constructor calls through defaults. Add finite
validators for optional simulator time and all numeric `GuidanceTarget` values.

- [ ] **Step 4: Implement the hold as a deep in-process module**

Use one public `step` method plus `reset`. Validate snapshot wall age/stale signals, monotonic
sequence/request/simulator time, identity, target validity/age, and phase before returning. Store no
clock-derived timestep and return the immutable original command.

- [ ] **Step 5: Run focused tests**

Run: `python -m pytest tests/test_hess_control.py -q`

Expected: PASS for hold/update/fail-closed cases.

- [ ] **Step 6: Commit**

```powershell
git add src/digital_pilot/types.py src/digital_pilot/control/guidance.py src/digital_pilot/control/__init__.py tests/test_hess_control.py
git commit -m "feat: add validated cognitive target hold"
```

### Task 2: Reuse the stateful Hess mathematical core and strict parameters

**Files:**
- Create: `src/digital_pilot/control/hess_core.py`
- Create: `src/digital_pilot/control/hess_config.py`
- Create: `configs/control_models/hess/manifest.yaml`
- Create: `docs/licenses/digital-pilot-platform-MIT.txt`
- Test: `tests/test_hess_core.py`

**Interfaces:**
- Consumes: `HessParameters`, fixed `dt_s`, scalar pitch tracking error in degrees.
- Produces: `HessPilotCore.step(error_deg, dt_s) -> HessStepResult`; `reset(dt_s) -> None`; `configuration_hash`.

- [ ] **Step 1: Write failing core tests copied/adapted from the source project**

```python
def test_hess_delay_histories_and_state_persist() -> None:
    core = HessPilotCore(parameters_no_remnant(tau0_s=0.03, tau1_s=0.02))
    core.reset(0.01)
    outputs = [core.step(float(index), 0.01) for index in range(5)]
    assert core.central_delay_steps == 3
    assert core.trend_delay_steps == 2
    assert outputs[1].error_rate != 0.0
    assert outputs[2].delayed_error_rate == 0.0
    assert outputs[3].delayed_error_rate != 0.0

def test_neuromuscular_response_is_stable_and_unity_gain() -> None:
    model = NeuromuscularModel(0.01, natural_frequency=10.0, damping_ratio=0.707)
    result = [model.step(1.0, 0.01) for _ in range(1000)][-1]
    assert result == pytest.approx(1.0, abs=2e-3)
```

Also test finite validation, fixed-timestep rejection, deterministic remnant seed, sigma bounds,
internal-model parameters, and absence of per-step reset.

- [ ] **Step 2: Run the core tests and verify missing-module failures**

Run: `python -m pytest tests/test_hess_core.py -q`

Expected: FAIL because Hess core/config modules do not exist.

- [ ] **Step 3: Implement strict Pydantic Hess configuration**

Copy parameter names/ranges and endpoint values from the source `HessConfig`; add controller/source
version fields and nullable pitch calibration. `extra="forbid"`; validators ensure all floats are
finite, `t2_true + delta_t2 > 0`, and calibration is either complete or absent.

- [ ] **Step 4: Port the source Hess core with attribution**

Retain `SampleDelay`, `ErrorRateEstimator`, `SigmaStrategy`, `ProprioceptiveFeedback`,
`PilotInternalModel`, `PilotRemnantModel`, and the central/local loop ordering. Replace only the
SciPy state-space helper with a deterministic NumPy discrete second-order realization and preserve
the source transfer function.

- [ ] **Step 5: Add source manifest and license**

Copy the exact MIT license. Copy the source parameter values into `manifest.yaml`, label them
`engineering_initialization`, and leave `pitch_gain_ratio_per_n`/`pitch_sign` null.

- [ ] **Step 6: Run focused tests**

Run: `python -m pytest tests/test_hess_core.py -q`

Expected: PASS with deterministic results.

- [ ] **Step 7: Commit**

```powershell
git add src/digital_pilot/control/hess_core.py src/digital_pilot/control/hess_config.py configs/control_models/hess/manifest.yaml docs/licenses/digital-pilot-platform-MIT.txt tests/test_hess_core.py
git commit -m "feat: reuse stateful Hess pilot core"
```

### Task 3: Standard ControlModel adapter, unsupported-axis delegation, and selection

**Files:**
- Modify: `src/digital_pilot/control/models.py`
- Create: `src/digital_pilot/control/hess.py`
- Create: `src/digital_pilot/control/factory.py`
- Modify: `src/digital_pilot/control/__init__.py`
- Test: `tests/test_hess_control.py`
- Test: `tests/test_contract_safety.py`

**Interfaces:**
- Consumes: `FlightGuidanceCommand`, `AircraftStateSnapshot`, explicit `dt_s`, legacy delegate.
- Produces: `HessControlModel.compute(command, snapshot, dt_s) -> ControlOutput`; `reset() -> None`;
  `build_control_model(selection, ...) -> ControlModel`.

- [ ] **Step 1: Add failing adapter and selection tests**

```python
def test_hess_owns_pitch_and_delegates_other_axes() -> None:
    legacy = RecordingLegacy(ControlOutput(control_model_id="legacy", pitch=.9, roll=.2, yaw=-.1, throttle=.7))
    hess = calibrated_hess(legacy=legacy, pitch_sign=1.0, gain=0.1)
    output = hess.compute(command("intent", pitch=5.0), snapshot(1, 1.0), dt_s=0.1)
    assert output.control_model_id == "hess"
    assert output.roll == 0.2 and output.yaw == -0.1 and output.throttle == 0.7
    assert output.metadata["axis_ownership"] == {"pitch": "hess", "roll": "legacy", "yaw": "legacy", "throttle": "legacy"}

def test_uncalibrated_hess_fails_closed() -> None:
    with pytest.raises(HessCalibrationError):
        uncalibrated_hess().compute(command("intent", pitch=5.0), snapshot(1, 1.0), 0.1)
```

Add tests that the target/error reaches Hess metadata, phase changes do not reset state, non-finite
mapping fails, legacy is the default, and model exceptions become Null output in `ControlModelLayer`.

- [ ] **Step 2: Run focused tests and verify failures**

Run: `python -m pytest tests/test_hess_control.py tests/test_contract_safety.py -q`

Expected: FAIL because the Hess adapter/factory and explicit timestep interface are absent.

- [ ] **Step 3: Extend `ControlModel.compute` with optional explicit timestep**

Change the protocol and layer to accept `dt_s: float | None = None`. Existing stateless models ignore
it; Hess requires it. Keep two-argument calls source compatible.

- [ ] **Step 4: Implement force mapping and composite output**

Validate semantic pitch target/state, fixed dt, identity/time continuity, calibration, finite raw
output, deadzone, sign/gain/bias, rate limit, and pitch limit. Delegate first, replace only pitch, and
attach the complete Hess step state and provenance metadata.

- [ ] **Step 5: Implement the small controller factory**

Support `legacy`, `hess`, and `shadow_compare` selections. Do not create gateway objects. The factory
requires explicit Hess parameters/profile and returns legacy by default.

- [ ] **Step 6: Add static XPC-containment test**

Parse imports in `control/hess*.py` and assert no `socket`, `simulator`, `xpc`, `flight_control`, or
`ground_control` import occurs. Exercise the adapter with a fake delegate and assert no writer call.

- [ ] **Step 7: Run focused tests**

Run: `python -m pytest tests/test_hess_control.py tests/test_contract_safety.py -q`

Expected: PASS.

- [ ] **Step 8: Commit**

```powershell
git add src/digital_pilot/control tests/test_hess_control.py tests/test_contract_safety.py
git commit -m "feat: adapt Hess to standard control output"
```

### Task 4: Shadow runtime selection, target-hold cadence, provenance, and comparison telemetry

**Files:**
- Modify: `src/digital_pilot/config/loader.py`
- Modify: `src/digital_pilot/cli.py`
- Modify: `src/digital_pilot/runtime.py`
- Modify: `src/digital_pilot/registry/manifest.py`
- Test: `tests/test_runtime.py`
- Create: `tests/test_hess_integration.py`

**Interfaces:**
- Consumes: CLI/runtime controller selection and optional explicit calibration overrides.
- Produces: existing manifest/telemetry/summary plus Hess provenance and `simulator_writes: 0`.

- [ ] **Step 1: Write failing offline integration tests**

```python
@pytest.mark.asyncio
async def test_hess_shadow_fixture_records_full_chain_and_zero_writes(tmp_path: Path) -> None:
    runtime = calibrated_fixture_runtime(tmp_path, control_model_id="hess")
    _, _, summary_path = await runtime.run()
    summary = json.loads(summary_path.read_text())
    events = read_jsonl(summary_path.with_name("telemetry.jsonl"))
    assert summary["simulator_writes"] == 0
    assert {"guidance.command", "control.hess", "control.output", "safety.decision"} <= {event["event_type"] for event in events}

@pytest.mark.asyncio
async def test_shadow_compare_never_constructs_or_calls_a_writer(tmp_path: Path) -> None:
    summary = await run_compare_fixture(tmp_path)
    assert summary["simulator_writes"] == 0
```

- [ ] **Step 2: Run runtime/integration tests and verify selection failures**

Run: `python -m pytest tests/test_runtime.py tests/test_hess_integration.py -q`

Expected: FAIL because runtime only hardcodes cascaded PID.

- [ ] **Step 3: Add runtime/CLI selection inputs**

Accept `legacy|hess|shadow_compare`, version, and explicit optional pitch calibration. Do not set
calibration defaults. Include normalized controller/profile/config provenance in the run manifest.

- [ ] **Step 4: Route guidance through target hold and configured controller**

Create one hold/controller per run, supply the deterministic sample period, and emit dedicated Hess
reference/internal/output events before the existing standard control and safety events. Keep the
runtime gateway type read-only.

- [ ] **Step 5: Implement comparison-only telemetry**

Compute legacy and Hess outputs from the same held target and snapshot; emit both and their numeric
deltas. Do not pass either to a write capability and retain the literal summary count of zero.

- [ ] **Step 6: Run focused integration tests and safe CLI fixture**

Run: `python -m pytest tests/test_runtime.py tests/test_hess_integration.py -q`

Run: `python -m digital_pilot.cli run-shadow --source fixture --duration-s 0`

Expected: tests PASS; CLI reports legacy mode and `simulator_writes: 0`.

- [ ] **Step 7: Commit**

```powershell
git add src/digital_pilot/config/loader.py src/digital_pilot/cli.py src/digital_pilot/runtime.py src/digital_pilot/registry/manifest.py tests/test_runtime.py tests/test_hess_integration.py
git commit -m "feat: add zero-write Hess shadow modes"
```

### Task 5: Full-mission controller injection and standard guidance bridge

**Files:**
- Modify: `src/digital_pilot/full_mission.py`
- Modify: `src/digital_pilot/mission_execution.py`
- Create: `src/digital_pilot/control/mission.py`
- Modify: `src/digital_pilot/control/__init__.py`
- Modify: `tests/test_full_mission.py`

**Interfaces:**
- Consumes: `MissionGuidance`, snapshot, `dt_s`, injected mission controller.
- Produces: standard `FlightGuidanceCommand` provenance and standard `ControlOutput`; legacy default
  remains `ClosedLoopMissionController`.

- [ ] **Step 1: Write failing mission seam tests**

```python
def test_mission_guidance_bridge_preserves_semantic_targets() -> None:
    command = mission_guidance.to_flight_guidance(snapshot)
    assert command.target.pitch_deg == mission_guidance.target_pitch_deg
    assert command.target.heading_deg == mission_guidance.target_heading_deg
    assert command.target.altitude_ft == mission_guidance.target_altitude_ft
    assert command.phase == mission_guidance.phase.value

def test_executor_accepts_injected_hess_controller_without_changing_writer() -> None:
    controller = RecordingMissionController()
    executor = make_executor(controller=controller, gateway=FakeControlledGateway())
    # One offline fake-endpoint step proves controller injection; existing permit/readback fake remains.
    assert executor.controller is controller
```

Add regression coverage that default executor controller is legacy, target replacement does not reset
Hess, discrete actions never touch the injected continuous controller, and stale/autopilot/manual
conflict paths abort before a normal control write.

- [ ] **Step 2: Run mission tests and verify failures**

Run: `python -m pytest tests/test_full_mission.py -q`

Expected: FAIL because mission guidance has no standard bridge and executor hardcodes PID.

- [ ] **Step 3: Add `MissionGuidance.to_flight_guidance`**

Map heading/airspeed/altitude/pitch/roll plus phase, rule, waypoint, snapshot identity/time, and a
short validity interval into the standard immutable guidance command. Keep throttle in mission
metadata for the legacy delegate; do not put mission decisions in Hess.

- [ ] **Step 4: Add `HessMissionController`**

Wrap the existing `ClosedLoopMissionController` as unsupported-axis delegate, route the bridged
command through `CognitiveTargetHold` and Hess pitch adapter, and return standard `ControlOutput`.
Preserve the source `MissionGuidance` only for legacy computation and audit metadata.

- [ ] **Step 5: Inject the mission controller**

Add optional `controller` to `FullMissionExecutor.__init__`; use legacy when omitted. Do not modify
`_write_control`, permit issuance, controlled gateway calls, or readback logic.

- [ ] **Step 6: Run mission regression tests**

Run: `python -m pytest tests/test_full_mission.py -q`

Expected: PASS with legacy behavior unchanged and injected Hess seam covered by fakes only.

- [ ] **Step 7: Commit**

```powershell
git add src/digital_pilot/full_mission.py src/digital_pilot/mission_execution.py src/digital_pilot/control/mission.py src/digital_pilot/control/__init__.py tests/test_full_mission.py
git commit -m "feat: inject selectable full-mission controller"
```

### Task 6: Safety, legacy, determinism, documentation, and full offline verification

**Files:**
- Modify: `tests/test_flight_control.py`
- Modify: `tests/test_contract_safety.py`
- Modify: `tests/test_hess_integration.py`
- Modify: `README.md`
- Create: `docs/architecture/hess_control_integration.md`

**Interfaces:**
- Consumes: completed architecture and all acceptance criteria.
- Produces: regression evidence and operator-facing architecture/calibration limits.

- [ ] **Step 1: Add remaining failing boundary tests**

Exercise Hess-origin `ControlOutput` through `FlightEnvelopeSupervisor` for accepted finite values
and rejected rate/out-of-envelope values; verify autopilot rejection, manual conflict, emergency
reset, exact deterministic replay, pitch-step sign using test-only calibration, legacy output
regression, and discrete motor isolation.

- [ ] **Step 2: Run boundary tests and fix only demonstrated gaps**

Run: `python -m pytest tests/test_flight_control.py tests/test_contract_safety.py tests/test_hess_integration.py -q`

Expected: PASS after minimal fixes; no safety threshold or assertion is weakened.

- [ ] **Step 3: Document final architecture and calibration boundary**

Document original/updated data flow, field units/sources/frequencies/validity, pitch-only Hess mapping,
legacy axis ownership, copied source parameters, telemetry fields, safety seam, zero-write validation,
and remaining live calibration/staged-validation requirements. State that G12/G13/G14 conclusions are
unchanged.

- [ ] **Step 4: Provision the supported test runtime if necessary**

Use `uv venv --python 3.11 .venv` and install the project plus dev requirements into this ignored
local environment. Do not change global Python or copy an old environment.

- [ ] **Step 5: Run fresh full verification**

```powershell
& .venv/Scripts/python.exe -m ruff check src scripts tests
& .venv/Scripts/python.exe -m mypy src scripts
& .venv/Scripts/python.exe -m pytest
& .venv/Scripts/python.exe -m digital_pilot.cli run-shadow --source fixture --duration-s 0
git diff --check HEAD~1
git status --short
```

Expected: Ruff exit 0, mypy exit 0, pytest reports zero failures, fixture summary reports
`simulator_writes: 0`, and only the pre-existing untracked handoff file remains outside committed
work.

- [ ] **Step 6: Audit requirements and commit**

Re-read the design acceptance checklist, inspect imports/diff/config hashes, and record any
unavoidable calibration limitations without claiming live validation.

```powershell
git add README.md docs/architecture/hess_control_integration.md tests
git commit -m "docs: document Hess control safety and validation"
```

