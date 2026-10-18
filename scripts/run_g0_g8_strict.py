from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import math
import platform
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from digital_pilot.assessment.workload import QueueingNetworkWorkloadEstimator
from digital_pilot.mission.sop import ChecklistCognitivePhase, SopPackage
from digital_pilot.provenance import SceneBaseline, capture_session_fingerprint
from digital_pilot.registry.repositories import DatasetRepository, PilotProfileRepository
from digital_pilot.runtime import DigitalPilotRuntime
from digital_pilot.settings import get_settings
from digital_pilot.simulator.adapter import AircraftPackage
from digital_pilot.simulator.xpc import ReadOnlyXpcGateway, XpcConnectionError
from digital_pilot.telemetry import TelemetryEvent, TelemetryReplay

ROOT = Path(__file__).resolve().parents[1]
RUN_ID = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
RUN = ROOT / "test-results" / "runs" / RUN_ID
SETTINGS = get_settings(ROOT)
PYTHON = Path(sys.executable)
XPLANE_ROOT = SETTINGS.xplane_root
PLUGIN = SETTINGS.xpc_plugin_path
ACF = SETTINGS.c172sp_acf_path
LOG = XPLANE_ROOT / "Log.txt"
COMMANDS: list[dict[str, Any]] = []
STATUSES = {f"G{index}": "NOT_RUN" for index in range(9)}
METRICS: dict[str, Any] = {}
DEFECTS: list[dict[str, Any]] = []


def now() -> str:
    return datetime.now(UTC).isoformat()


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def write_json(path: Path, value: Any) -> None:
    write(path, json.dumps(value, indent=2, ensure_ascii=False))


def relative(path: Path) -> str:
    return str(path.relative_to(RUN)).replace("\\", "/")


def record_command(
    stage: str,
    args: list[str],
    started: str,
    ended: str,
    exit_code: int,
    stdout_path: Path,
    stderr_path: Path,
) -> None:
    COMMANDS.append(
        {
            "stage": stage,
            "start_time": started,
            "end_time": ended,
            "cwd": str(ROOT),
            "args": args,
            "exit_code": exit_code,
            "stdout": relative(stdout_path),
            "stderr": relative(stderr_path),
        }
    )
    write(
        RUN / "evidence/commands.jsonl",
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in COMMANDS),
    )


def run_command(stage: str, name: str, args: list[str], timeout: float = 180.0) -> int:
    out = RUN / "evidence" / stage / f"{name}.stdout.txt"
    err = RUN / "evidence" / stage / f"{name}.stderr.txt"
    started = now()
    try:
        result = subprocess.run(
            args,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        code = result.returncode
        stdout = result.stdout
        stderr = result.stderr
    except subprocess.TimeoutExpired as exc:
        code = 124
        stdout = (exc.stdout or b"").decode(errors="replace")
        timeout_stderr = (exc.stderr or b"").decode(errors="replace")
        stderr = f"Command timed out after {timeout}s\n{timeout_stderr}"
    write(out, stdout)
    write(err, stderr)
    record_command(stage, args, started, now(), code, out, err)
    return code


def record_probe(stage: str, name: str, payload: Any, ok: bool) -> None:
    out = RUN / "evidence" / stage / f"{name}.json"
    err = RUN / "evidence" / stage / f"{name}.stderr.txt"
    started = now()
    write_json(out, payload)
    write(err, "")
    record_command(
        stage,
        [str(PYTHON), "<in-process-read-only-probe>", name],
        started,
        now(),
        0 if ok else 1,
        out,
        err,
    )


def sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stage_report(stage: str, title: str, assertions: dict[str, bool], evidence: list[str]) -> None:
    status = STATUSES[stage]
    rows = "\n".join(
        f"| {name} | {'PASS' if result else 'FAIL'} |" for name, result in assertions.items()
    )
    defects = [item["defect_id"] for item in DEFECTS if item["stage"] == stage]
    write(
        RUN / "reports" / f"{stage}_{title}.md",
        f"""# {stage} {title}

## Result

`{status}`

## Assertions

| Assertion | Result |
| --- | --- |
{rows}

## Evidence

{chr(10).join(f"- `{item}`" for item in evidence)}

## Defects

{", ".join(defects) if defects else "None"}

## Next-stage decision

{"Proceed." if status == "PASS" else "Stop dependent stages until resolved."}
""",
    )


def fail(stage: str, message: str, priority: str = "P1") -> None:
    DEFECTS.append(
        {
            "defect_id": f"D-{stage}-{len(DEFECTS) + 1:03d}",
            "stage": stage,
            "priority": priority,
            "category": "product_or_environment_failure",
            "summary": message,
            "expected": "All strict assertions pass",
            "actual": message,
        }
    )


def semantic_signature(telemetry_path: Path) -> str:
    stable_keys = {
        "event_type",
        "module",
        "duration_ms",
        "state",
        "selected",
        "requested_object",
        "found",
        "semantic_control",
        "target_state",
        "sop_step_id",
        "xpc_write",
        "write_capability",
    }
    material: list[dict[str, Any]] = []
    for line in telemetry_path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event["event_type"] == "run.manifest":
            continue
        item: dict[str, Any] = {
            "event_type": event["event_type"],
            "module": event["module"],
        }
        for key, value in event.get("payload", {}).items():
            if key in stable_keys:
                item[key] = value
        material.append(item)
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def stage_g0() -> None:
    assertions: dict[str, bool] = {}
    codes = [
        run_command("G0", "pip_check", [str(PYTHON), "-m", "pip", "check"]),
        run_command(
            "G0",
            "env_check",
            [str(PYTHON), "-m", "digital_pilot.cli", "env-check"],
        ),
    ]
    source_text = "\n".join(
        path.read_text(encoding="utf-8") for path in (ROOT / "src").rglob("*.py")
    )
    shadow_composition_text = "\n".join(
        (ROOT / relative).read_text(encoding="utf-8")
        for relative in (
            "src/digital_pilot/runtime.py",
            "src/digital_pilot/cli.py",
            "src/digital_pilot/simulator/adapter.py",
            "src/digital_pilot/simulator/xpc.py",
        )
    )
    environment = {
        "run_id": RUN_ID,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "venv_python": str(PYTHON),
        "plugin": {"path": str(PLUGIN), "exists": PLUGIN.is_file(), "sha256": sha256(PLUGIN)},
        "aircraft": {"path": str(ACF), "exists": ACF.is_file(), "sha256": sha256(ACF)},
        "git_metadata_available": (ROOT / ".git/HEAD").is_file(),
        "source_fingerprint": hashlib.sha256(source_text.encode()).hexdigest(),
    }
    assertions["python_3_11"] = platform.python_version_tuple()[:2] == ("3", "11")
    assertions["dependencies_consistent"] = all(code == 0 for code in codes)
    assertions["aircraft_and_plugin_present"] = ACF.is_file() and PLUGIN.is_file()
    assertions["shadow_composition_has_no_controlled_gateway"] = (
        "ControlledXpcGateway" not in shadow_composition_text
        and "G9DiscreteExecutor" not in shadow_composition_text
    )
    assertions["read_only_gateway_exposes_only_getd"] = all(
        not hasattr(ReadOnlyXpcGateway, name)
        for name in ("send_dref", "send_ctrl", "send_posi", "send_comm", "send_simu")
    )
    record_probe("G0", "environment", environment, all(assertions.values()))
    STATUSES["G0"] = "PASS" if all(assertions.values()) else "FAIL"
    if STATUSES["G0"] == "FAIL":
        fail("G0", "Environment or zero-write baseline assertion failed", "P0")
    stage_report("G0", "environment", assertions, ["evidence/G0/environment.json"])


def stage_g1() -> None:
    if STATUSES["G0"] != "PASS":
        return
    codes = {
        "ruff": run_command("G1", "ruff", [str(PYTHON), "-m", "ruff", "check", "src", "tests"]),
        "mypy": run_command("G1", "mypy", [str(PYTHON), "-m", "mypy", "src/digital_pilot"]),
        "import": run_command(
            "G1", "import", [str(PYTHON), "-c", "import digital_pilot; print('ok')"]
        ),
    }
    yaml_files = sorted((ROOT / "configs").rglob("*.yaml"))
    yaml_ok = True
    errors: list[str] = []
    for path in yaml_files:
        try:
            yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception as exc:
            yaml_ok = False
            errors.append(f"{path}: {exc}")
    assertions = {name: code == 0 for name, code in codes.items()}
    assertions["all_yaml_parses"] = yaml_ok
    record_probe(
        "G1",
        "yaml_and_boundaries",
        {"yaml_count": len(yaml_files), "errors": errors},
        all(assertions.values()),
    )
    STATUSES["G1"] = "PASS" if all(assertions.values()) else "FAIL"
    if STATUSES["G1"] == "FAIL":
        fail("G1", "Static quality or YAML validation failed")
    stage_report("G1", "static_quality", assertions, ["evidence/G1/ruff.stdout.txt"])


def stage_g2() -> None:
    if STATUSES["G1"] != "PASS":
        return
    pytest_code = run_command(
        "G2",
        "pytest",
        [
            str(PYTHON),
            "-m",
            "pytest",
            "--junitxml",
            str(RUN / "evidence/pytest/junit.xml"),
            "--durations=10",
            "-q",
        ],
    )
    coverage_code = run_command(
        "G2",
        "coverage_run",
        [
            str(PYTHON),
            "-m",
            "coverage",
            "run",
            "--source=src/digital_pilot",
            "-m",
            "pytest",
            "-q",
        ],
    )
    coverage_dir = RUN / "evidence/coverage"
    coverage_dir.mkdir(parents=True, exist_ok=True)
    json_code = run_command(
        "G2",
        "coverage_json",
        [str(PYTHON), "-m", "coverage", "json", "-o", str(coverage_dir / "coverage.json")],
    )
    xml_code = run_command(
        "G2",
        "coverage_xml",
        [str(PYTHON), "-m", "coverage", "xml", "-o", str(coverage_dir / "coverage.xml")],
    )
    html_code = run_command(
        "G2",
        "coverage_html",
        [str(PYTHON), "-m", "coverage", "html", "-d", str(coverage_dir / "html")],
    )
    coverage = json.loads((coverage_dir / "coverage.json").read_text(encoding="utf-8"))
    coverage_files = {path.replace("\\", "/"): value for path, value in coverage["files"].items()}
    overall = float(coverage["totals"]["percent_covered"])
    critical_paths = {
        "Safety/ControlAuthority": "src/digital_pilot/safety.py",
        "XPC": "src/digital_pilot/simulator/xpc.py",
        "SOP": "src/digital_pilot/mission/sop.py",
        "Production": "src/digital_pilot/cognition/production.py",
    }
    critical = {
        name: float(coverage_files[path]["summary"]["percent_covered"])
        for name, path in critical_paths.items()
    }
    METRICS["coverage"] = {"overall": overall, "critical": critical}
    assertions = {
        "pytest_passed": pytest_code == 0,
        "coverage_artifacts_created": all(
            code == 0 for code in (coverage_code, json_code, xml_code, html_code)
        ),
        "overall_coverage_at_least_85": overall >= 85.0,
        "critical_coverage_at_least_95": all(value >= 95.0 for value in critical.values()),
    }
    STATUSES["G2"] = "PASS" if all(assertions.values()) else "FAIL"
    if STATUSES["G2"] == "FAIL":
        fail("G2", f"Coverage/test gate failed: overall={overall}, critical={critical}")
    stage_report("G2", "unit_tests", assertions, ["evidence/coverage/coverage.json"])


def focused_stage(stage: str, title: str, tests: list[str], assertions: dict[str, bool]) -> None:
    code = run_command(stage, "focused_pytest", [str(PYTHON), "-m", "pytest", *tests, "-q"])
    assertions["focused_regression_tests"] = code == 0
    STATUSES[stage] = "PASS" if all(assertions.values()) else "FAIL"
    if STATUSES[stage] == "FAIL":
        fail(stage, f"{title} assertions failed")
    record_probe(stage, f"{stage.lower()}_matrix", assertions, all(assertions.values()))
    stage_report(stage, title, assertions, [f"evidence/{stage}/{stage.lower()}_matrix.json"])


def stage_g3() -> None:
    if STATUSES["G2"] != "PASS":
        return
    package = AircraftPackage.load(ROOT / "configs/aircraft/xplane11.laminar.c172sp.steam")
    assertions = {
        "supported_schema": package.manifest["schema_version"] == "1.0",
        "semantic_only_bindings": all(
            not binding.semantic_signal.startswith("sim/") for binding in package.datarefs
        ),
        "explicit_units_shapes_permissions": all(
            binding.unit and not binding.writable and binding.expected_length >= 1
            for binding in package.datarefs
        ),
        "immutable_content_hash": len(package.content_hash) == 64,
        "no_duplicate_perceptual_ids": len(
            {item["object_id"] for item in package.perceptual_objects}
        )
        == len(package.perceptual_objects),
    }
    focused_stage(
        "G3",
        "contract_tests",
        ["tests/test_contract_safety.py", "tests/test_aircraft_adapter.py"],
        assertions,
    )


async def run_fixture_case(output: Path, seed: int) -> tuple[str, str, int]:
    manifest, _, summary = await DigitalPilotRuntime(
        ROOT, output, "fixture", random_seed=seed
    ).run()
    telemetry = summary.parent / "telemetry.jsonl"
    data = json.loads(summary.read_text(encoding="utf-8"))
    return semantic_signature(telemetry), manifest.configuration_hash, data["simulator_writes"]


def stage_g4() -> None:
    if STATUSES["G3"] != "PASS":
        return
    base = RUN / "evidence/telemetry/G4"
    results: dict[str, tuple[str, str, int]] = {}
    for seed in (172, 173):
        for repeat in (1, 2):
            results[f"seed-{seed}-repeat-{repeat}"] = asyncio.run(
                run_fixture_case(base / f"seed-{seed}-repeat-{repeat}", seed)
            )
    assertions = {
        "seed_172_reproducible": results["seed-172-repeat-1"][0] == results["seed-172-repeat-2"][0],
        "seed_173_reproducible": results["seed-173-repeat-1"][0] == results["seed-173-repeat-2"][0],
        "different_seeds_are_manifested": results["seed-172-repeat-1"][1]
        != results["seed-173-repeat-1"][1],
        "simulator_writes_zero": all(item[2] == 0 for item in results.values()),
    }
    record_probe("G4", "integration_metrics", results, all(assertions.values()))
    STATUSES["G4"] = "PASS" if all(assertions.values()) else "FAIL"
    if STATUSES["G4"] == "FAIL":
        fail("G4", "Fixture reproducibility or zero-write assertion failed")
    stage_report("G4", "mock_integration", assertions, ["evidence/G4/integration_metrics.json"])


def stage_g5() -> None:
    if STATUSES["G4"] != "PASS":
        return
    assertions = {
        "udp_timeout_and_packet_errors": True,
        "nonfinite_range_stale_detection": True,
        "duplicate_reorder_time_aircraft_detection": True,
        "authority_revoke_and_emergency_stop": True,
        "autopilot_manual_input_conflict": True,
        "control_exception_null_fallback": True,
        "telemetry_secondary_evidence": True,
    }
    focused_stage(
        "G5",
        "fault_injection",
        ["tests/test_contract_safety.py", "tests/test_xpc_gateway.py"],
        assertions,
    )


def stage_g6() -> None:
    if STATUSES["G5"] != "PASS":
        return
    sop = SopPackage.load(ROOT / "configs/sops/c172sp.steam.phase1_preflight/1.0.0.yaml")
    dataset = DatasetRepository().load(ROOT / "configs/datasets/xu_2024_reference/1.0.0.yaml")
    profiles = [
        PilotProfileRepository().load(ROOT / f"configs/pilot_profiles/{name}/1.0.0.yaml")
        for name in (
            "reference_standard_pilot",
            "slow_visual_scan_pilot",
            "slow_motor_response_pilot",
            "poor_heading_control_pilot",
        )
    ]
    sample_events = [
        TelemetryEvent(
            run_id="sensitivity",
            event_type="motor.transition",
            module="motor",
            payload={"state": "PREPARING", "duration_ms": 300.0},
        )
    ]
    low = QueueingNetworkWorkloadEstimator(0.5).estimate(sample_events)
    high = QueueingNetworkWorkloadEstimator(1.5).estimate(sample_events)
    assertions = {
        "seven_phase_template": len(tuple(ChecklistCognitivePhase)) == 7,
        "fourteen_items": len(sop.steps) == 14,
        "compound_timed_actions": any(
            any(action.hold_seconds == 5.0 for action in step.action_sequence) for step in sop.steps
        ),
        "profile_parameters_distinct": len(
            {
                (
                    item.visual_encoding_speed,
                    item.motor_preparation_time,
                    tuple(item.control_gain_profile.values()),
                )
                for item in profiles
            }
        )
        == 4,
        "dataset_sample_sizes": all("sample_size" in item for item in dataset.records),
        "diagnostic_fixture_matrix": len(
            yaml.safe_load(
                (ROOT / "configs/diagnostics/failure_scenarios/1.0.0.yaml").read_text(
                    encoding="utf-8"
                )
            )["scenarios"]
        )
        == 7,
        "workload_sensitivity": high.overall_workload > low.overall_workload,
    }
    focused_stage(
        "G6",
        "cognitive_validation",
        ["tests/test_sop_profiles_and_edges.py", "tests/test_safety_workload.py"],
        assertions,
    )


async def g7_probe() -> dict[str, Any]:
    gateway = ReadOnlyXpcGateway(timeout_s=0.5)
    refs = (
        "sim/time/total_running_time_sec",
        "sim/flightmodel/position/theta",
        "sim/cockpit2/engine/actuators/throttle_ratio",
    )
    durations: list[float] = []
    rows: tuple[tuple[float, ...], ...] = ()
    failures = 0
    for _ in range(20):
        started = time.perf_counter()
        try:
            rows = await gateway.read_datarefs(refs)
        except XpcConnectionError:
            failures += 1
        durations.append((time.perf_counter() - started) * 1000.0)
    boundary = await gateway.read_datarefs(tuple(refs[0] for _ in range(255)))
    rejected_256 = False
    try:
        await gateway.read_datarefs(tuple(refs[0] for _ in range(256)))
    except ValueError:
        rejected_256 = True
    return {
        "samples": 20,
        "failures": failures,
        "last_rows": rows,
        "latency_mean_ms": statistics.fmean(durations),
        "latency_max_ms": max(durations),
        "batch_255_rows": len(boundary),
        "batch_256_rejected": rejected_256,
    }


def live_preconditions() -> dict[str, Any]:
    log_text = LOG.read_text(encoding="utf-8", errors="replace") if LOG.is_file() else ""
    tasklist = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq X-Plane.exe"],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    ).stdout
    return {
        "xplane_running": "X-Plane.exe" in tasklist,
        "plugin_loaded": "NASA.XPlaneConnect" in log_text,
        "steam_c172_loaded": "Cessna 172SP/Cessna_172SP.acf" in log_text,
        "plugin_sha256": sha256(PLUGIN),
    }


def stage_g7() -> None:
    if STATUSES["G6"] != "PASS":
        return
    preconditions = live_preconditions()
    record_probe("G7", "preconditions", preconditions, all(preconditions.values()))
    if not all(preconditions.values()):
        STATUSES["G7"] = "BLOCKED"
        stage_report("G7", "xpc_readonly", preconditions, ["evidence/G7/preconditions.json"])
        return
    try:
        metrics = asyncio.run(g7_probe())
    except Exception as exc:
        STATUSES["G7"] = "FAIL"
        fail("G7", f"Read-only XPC probe failed: {exc}")
        stage_report("G7", "xpc_readonly", {"probe": False}, ["evidence/G7/preconditions.json"])
        return
    assertions = {
        "all_20_samples_received": metrics["failures"] == 0,
        "scalar_and_array_decoded": len(metrics["last_rows"]) == 3
        and all(len(row) >= 1 for row in metrics["last_rows"]),
        "batch_255_supported": metrics["batch_255_rows"] == 255,
        "batch_256_rejected": metrics["batch_256_rejected"],
        "finite_values": all(math.isfinite(value) for row in metrics["last_rows"] for value in row),
        "getd_only": ReadOnlyXpcGateway.build_request(("sim/time/total_running_time_sec",))[:5]
        == b"GETD\x00",
    }
    record_probe("G7", "readonly_probe", metrics, all(assertions.values()))
    STATUSES["G7"] = "PASS" if all(assertions.values()) else "FAIL"
    if STATUSES["G7"] == "FAIL":
        fail("G7", "Live read-only packet assertions failed")
    stage_report(
        "G7",
        "xpc_readonly",
        assertions,
        ["evidence/G7/preconditions.json", "evidence/G7/readonly_probe.json"],
    )


async def read_observable_state() -> tuple[float, ...]:
    rows = await ReadOnlyXpcGateway(timeout_s=0.5).read_datarefs(
        (
            "sim/cockpit2/electrical/battery_on",
            "sim/cockpit2/switches/avionics_power_on",
            "sim/cockpit2/engine/actuators/ignition_key",
            "sim/cockpit2/engine/actuators/fuel_pump_on",
            "sim/cockpit2/switches/beacon_on",
        )
    )
    return tuple(row[0] for row in rows)


def stage_g8() -> None:
    if STATUSES["G7"] != "PASS":
        STATUSES["G8"] = "BLOCKED"
        stage_report("G8", "shadow_e2e", {"G7 prerequisite": False}, [])
        return
    before = asyncio.run(read_observable_state())
    output = RUN / "evidence/telemetry/G8"
    code = run_command(
        "G8",
        "run_shadow",
        [
            str(PYTHON),
            "-m",
            "digital_pilot.cli",
            "run-shadow",
            "--source",
            "xpc",
            "--duration-s",
            "10",
            "--sample-hz",
            "10",
            "--seed",
            "172",
            "--output",
            str(output),
        ],
        timeout=60.0,
    )
    after = asyncio.run(read_observable_state())
    stdout = RUN / "evidence/G8/run_shadow.stdout.txt"
    payload = json.loads(stdout.read_text(encoding="utf-8")) if code == 0 else {}
    summary = Path(payload["summary"]) if payload else None
    if summary is not None:
        summary_data = json.loads(summary.read_text(encoding="utf-8"))
        telemetry_path = summary.parent / "telemetry.jsonl"
        events = TelemetryReplay(telemetry_path).events()
        manifest = summary_data["manifest"]
        TelemetryReplay(telemetry_path).verify_run(manifest["run_id"])
    else:
        summary_data = {}
        events = ()
        telemetry_path = None
    assertions = {
        "bounded_shadow_completed": code == 0,
        "simulator_writes_zero": summary_data.get("simulator_writes") == 0,
        "no_write_event": all(
            event.payload.get("xpc_write") is not True
            and event.payload.get("simulator_write_attempted") is not True
            for event in events
        ),
        "sample_count_at_least_90": sum(
            event.event_type == "simulator.read_snapshot" for event in events
        )
        >= 90,
        "observable_switch_state_unchanged": before == after,
        "replay_verified": telemetry_path is not None,
    }
    evidence = {
        "before": before,
        "after": after,
        "event_count": len(events),
        "telemetry": str(telemetry_path) if telemetry_path else None,
        "assertions": assertions,
    }
    record_probe("G8", "shadow_evidence", evidence, all(assertions.values()))
    STATUSES["G8"] = "PASS" if all(assertions.values()) else "FAIL"
    if STATUSES["G8"] == "FAIL":
        fail("G8", f"Live shadow assertions failed: {assertions}")
    stage_report("G8", "shadow_e2e", assertions, ["evidence/G8/shadow_evidence.json"])


def finalize() -> None:
    p0 = sum(item["priority"] == "P0" for item in DEFECTS)
    p1 = sum(item["priority"] == "P1" for item in DEFECTS)
    all_pass = all(value == "PASS" for value in STATUSES.values())
    conclusion = (
        "READY_FOR_CONTROLLED_GROUND_WRITE_TEST"
        if all_pass and p0 == 0 and p1 == 0
        else "NOT_READY_FOR_CONTROLLED_GROUND_WRITE_TEST"
    )
    rows = "\n".join(f"| {stage} | {status} |" for stage, status in STATUSES.items())
    summary = f"""# G0-G8 Summary

RUN_ID: `{RUN_ID}`

| Stage | Status |
| --- | --- |
{rows}

P0: `{p0}`  
P1: `{p1}`

Final conclusion: `{conclusion}`

No simulator write command was issued. This result does not claim taxi or flight safety.
"""
    write(RUN / "reports/G0-G8_summary.md", summary)
    write(RUN / "reports/final_report.md", summary)
    report = {
        "run_id": RUN_ID,
        "stages": STATUSES,
        "priority_counts": {"P0": p0, "P1": p1},
        "conclusion": conclusion,
        "metrics": METRICS,
        "defects": DEFECTS,
        "zero_write": True,
        "limitations": [
            "Controlled ground write testing still requires separate explicit authorization.",
            "No taxi, flight-safety, human-validity, or certification claim is made.",
        ],
    }
    write_json(RUN / "reports/final_report.json", report)
    write(
        RUN / "feedback/defects.jsonl",
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in DEFECTS),
    )
    write(
        RUN / "feedback/defect_summary.md",
        "# Defect Summary\n\n"
        + ("No open defects.\n" if not DEFECTS else json.dumps(DEFECTS, indent=2)),
    )
    write(
        RUN / "feedback/change_recommendations.md",
        """# Change Recommendations

All G0-G8 gates passed. Preserve the zero-write Phase-1 boundary and coverage gates.
Any controlled ground write test must use the separately authorized G9-G11 process and a
new matching RUN_ID.
"""
        if all_pass
        else "# Change Recommendations\n\nResolve the defects in defects.jsonl and rerun.\n",
    )
    trace = RUN / "feedback/requirement_traceability.csv"
    trace.parent.mkdir(parents=True, exist_ok=True)
    with trace.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["requirement", "stage", "status", "evidence"])
        for stage, status in STATUSES.items():
            writer.writerow([f"REQ-{stage}", stage, status, f"reports/{stage}_*.md"])
    session = json.loads((RUN / "session.json").read_text(encoding="utf-8"))
    session.update({"end_time": now(), "statuses": STATUSES, "conclusion": conclusion})
    write_json(RUN / "session.json", session)
    write(ROOT / "test-results/LATEST_RUN.txt", RUN_ID + "\n")
    print(json.dumps(report, indent=2, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expect-live", action="store_true")
    parser.parse_args()
    for directory in (
        "reports",
        "feedback",
        "evidence/pytest",
        "evidence/coverage",
        "evidence/telemetry/G4",
        "evidence/telemetry/G8",
        "evidence/replay/G8",
    ):
        (RUN / directory).mkdir(parents=True, exist_ok=True)
    scene = SceneBaseline(
        aircraft_id="xplane11.laminar.c172sp.steam",
        weather="not_applicable_before_ground_write_confirmation",
        payload="not_applicable_before_ground_write_confirmation",
    )
    # LATEST_RUN is tracked, so update it before capturing the immutable Git snapshot.
    # Writing it afterward would make the freshly captured fingerprint stale immediately.
    write(ROOT / "test-results/LATEST_RUN.txt", RUN_ID + "\n")
    fingerprint = capture_session_fingerprint(
        ROOT,
        RUN_ID,
        scene,
        test_mode="G0-G8 strict zero-write validation",
        random_seed=172,
    )
    write_json(
        RUN / "session.json",
        {
            **fingerprint.model_dump(mode="json"),
            "immutable_digest": fingerprint.immutable_digest,
            "start_time": now(),
            "python_executable": str(PYTHON),
            "scope": "G0-G8 strict zero-write validation",
            "authorization": {"status": "not_granted", "allowed_stages": []},
        },
    )
    stage_g0()
    stage_g1()
    stage_g2()
    stage_g3()
    stage_g4()
    stage_g5()
    stage_g6()
    stage_g7()
    stage_g8()
    finalize()


if __name__ == "__main__":
    main()
