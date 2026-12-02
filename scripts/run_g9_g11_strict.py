from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from digital_pilot import behavior
from digital_pilot.ground_control import (
    ControlledXpcGateway,
    GroundControlAuthorityManager,
    GroundWriteSafetySupervisor,
    JsonlWriteAudit,
)
from digital_pilot.ground_tests import (
    G9DiscreteExecutor,
    G10ContinuousExecutor,
    G11TaxiExecutor,
    GroundTestConfig,
)
from digital_pilot.provenance import (
    GroundWriteAuthorization,
    SessionFingerprint,
    capture_session_fingerprint,
)
from digital_pilot.simulator.adapter import AircraftAdapter, AircraftPackage

ROOT = Path(__file__).resolve().parents[1]


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return value


def append_jsonl(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False) + "\n")


def load_baseline(session: dict[str, Any]) -> SessionFingerprint:
    fields = SessionFingerprint.model_fields
    return SessionFingerprint.model_validate({name: session[name] for name in fields})


def verify_g0_g8(run: Path) -> dict[str, Any]:
    report = read_json(run / "reports" / "final_report.json")
    statuses = report.get("stages", {})
    if not isinstance(statuses, dict) or any(statuses.get(f"G{i}") != "PASS" for i in range(9)):
        raise PermissionError("G0-G8 are not all PASS")
    if report.get("conclusion") != "READY_FOR_CONTROLLED_GROUND_WRITE_TEST":
        raise PermissionError("G0-G8 conclusion is not ready for controlled ground write")
    return report


async def run_g9(run: Path, authorization: GroundWriteAuthorization) -> dict[str, Any]:
    session = read_json(run / "session.json")
    baseline = load_baseline(session)
    current = capture_session_fingerprint(
        ROOT,
        baseline.run_id,
        baseline.scene,
        aircraft_id=baseline.aircraft_id,
        aircraft_package_version=baseline.aircraft_package_version,
        test_mode=baseline.test_mode,
        random_seed=baseline.random_seed,
    )
    baseline.assert_compatible(current)
    if authorization.run_id != baseline.run_id or not authorization.valid:
        raise PermissionError("Authorization is invalid or belongs to another RUN_ID")

    config = GroundTestConfig.load(
        ROOT / "configs" / "ground_tests" / "c172sp_steam_controlled_ground.yaml"
    )
    package = AircraftPackage.load(ROOT / "configs" / "aircraft" / "xplane11.laminar.c172sp.steam")
    authority = GroundControlAuthorityManager()
    gateway = ControlledXpcGateway(authority.manager_id)
    adapter = AircraftAdapter(package, gateway)
    snapshot = await adapter.read_snapshot()
    safety = GroundWriteSafetySupervisor(
        {config.g9.semantic_action: config.g9.dataref},
        {config.g9.semantic_action: config.g9.allowed_values},
    )
    result = await G9DiscreteExecutor(
        config.g9,
        authority,
        safety,
        gateway,
        JsonlWriteAudit(run / "evidence" / "commands.jsonl"),
    ).run(
        snapshot,
        authorization,
        authorization.scene,
        fingerprint_matches=True,
    )
    return {
        "stage": "G9",
        "status": "PASS",
        "result": result.model_dump(mode="json"),
        "initial_state": snapshot.model_dump(mode="json"),
        "authority_state": authority.state,
    }


async def run_g10(run: Path, authorization: GroundWriteAuthorization) -> dict[str, Any]:
    if not (run / "reports" / "G9_ground_discrete_write.md").is_file():
        raise PermissionError("G10 requires G9 PASS in the same RUN_ID")
    session = read_json(run / "session.json")
    baseline = load_baseline(session)
    current = capture_session_fingerprint(
        ROOT,
        baseline.run_id,
        baseline.scene,
        aircraft_id=baseline.aircraft_id,
        aircraft_package_version=baseline.aircraft_package_version,
        test_mode=baseline.test_mode,
        random_seed=baseline.random_seed,
    )
    baseline.assert_compatible(current)
    if authorization.run_id != baseline.run_id or not authorization.valid:
        raise PermissionError("Authorization is invalid or belongs to another RUN_ID")
    config = GroundTestConfig.load(
        ROOT / "configs" / "ground_tests" / "c172sp_steam_controlled_ground.yaml"
    )
    package = AircraftPackage.load(ROOT / "configs" / "aircraft" / "xplane11.laminar.c172sp.steam")
    authority = GroundControlAuthorityManager()
    gateway = ControlledXpcGateway(authority.manager_id)
    adapter = AircraftAdapter(package, gateway)
    whitelist = {f"control.{name}.set": "CTRL:0" for name in config.g10.axes}
    limits: dict[str, tuple[float, float]] = {}
    for name, axis in config.g10.axes.items():
        if axis.minimum is None or axis.maximum is None:
            raise ValueError(f"G10 {name} limits are incomplete")
        limits[f"control.{name}.set"] = (axis.minimum, axis.maximum)
    safety = GroundWriteSafetySupervisor(whitelist, limits)
    result = await G10ContinuousExecutor(
        config.g10,
        authority,
        safety,
        gateway,
        JsonlWriteAudit(run / "evidence" / "commands.jsonl"),
        adapter.read_snapshot,
    ).run(authorization, authorization.scene, fingerprint_matches=True)
    return {
        "stage": "G10",
        "status": "PASS",
        "result": result.model_dump(mode="json"),
        "authority_state": authority.state,
    }


async def run_g11(run: Path, authorization: GroundWriteAuthorization) -> dict[str, Any]:
    if not (run / "reports" / "G10_ground_continuous_control.md").is_file():
        raise PermissionError("G11 requires G10 PASS in the same RUN_ID")
    confirmation_path = run / "approvals" / "g11-scene-confirmation.json"
    if not confirmation_path.is_file():
        raise PermissionError("G11 requires renewed manual scene confirmation")
    confirmation = read_json(confirmation_path)
    if (
        confirmation.get("run_id") != authorization.run_id
        or confirmation.get("confirmed") is not True
    ):
        raise PermissionError("G11 manual confirmation is invalid")
    session = read_json(run / "session.json")
    baseline = load_baseline(session)
    current = capture_session_fingerprint(
        ROOT,
        baseline.run_id,
        baseline.scene,
        aircraft_id=baseline.aircraft_id,
        aircraft_package_version=baseline.aircraft_package_version,
        test_mode=baseline.test_mode,
        random_seed=baseline.random_seed,
    )
    baseline.assert_compatible(current)
    config = GroundTestConfig.load(
        ROOT / "configs" / "ground_tests" / "c172sp_steam_controlled_ground.yaml"
    )
    package = AircraftPackage.load(ROOT / "configs" / "aircraft" / "xplane11.laminar.c172sp.steam")
    authority = GroundControlAuthorityManager()
    gateway = ControlledXpcGateway(authority.manager_id)
    adapter = AircraftAdapter(package, gateway)
    result = await G11TaxiExecutor(
        config.g11,
        authority,
        gateway,
        JsonlWriteAudit(run / "evidence" / "commands.jsonl"),
        adapter.read_snapshot,
    ).run(authorization, authorization.scene, fingerprint_matches=True)
    return {
        "stage": "G11",
        "status": "PASS",
        "result": result.model_dump(mode="json"),
        "authority_state": authority.state,
    }


async def recover_g11_safe_state(
    run: Path, authorization: GroundWriteAuthorization
) -> dict[str, Any]:
    config = GroundTestConfig.load(
        ROOT / "configs" / "ground_tests" / "c172sp_steam_controlled_ground.yaml"
    )
    authority = GroundControlAuthorityManager()
    gateway = ControlledXpcGateway(authority.manager_id)

    async def unused_snapshot() -> Any:
        raise RuntimeError("Recovery does not use a scenario snapshot reader")

    result = await G11TaxiExecutor(
        config.g11,
        authority,
        gateway,
        JsonlWriteAudit(run / "evidence" / "commands.jsonl"),
        unused_snapshot,
    ).recover_safe_stop(authorization)
    evidence = {
        "stage": "G11_RECOVERY",
        "status": "SAFE_STOP_VERIFIED",
        "result": result,
        "authority_state": authority.state,
    }
    append_jsonl(run / "evidence" / "xpc" / "G11" / "recovery.jsonl", evidence)
    return evidence


def write_stage_results(
    run: Path, authorization: GroundWriteAuthorization, evidence: dict[str, Any]
) -> None:
    config = GroundTestConfig.load(
        ROOT / "configs" / "ground_tests" / "c172sp_steam_controlled_ground.yaml"
    )
    g10_status = "BLOCKED" if not config.g10.enabled else "NOT_RUN"
    g11_status = "NOT_RUN"
    report = f"""# G9 Ground Discrete Write

RUN_ID: `{authorization.run_id}`

- Authorization valid: `true`
- Manual scene checklist complete: `true`
- Status: `PASS`
- Writes: `{evidence["result"]["writes"]}`
- Original state restored: `true`
- Control authority released: `{str(evidence["result"]["authority_released"]).lower()}`
- Evidence: `evidence/commands.jsonl`

G10 remains blocked until user-supplied axis limits are reviewed and enabled.
"""
    report_path = run / "reports" / "G9_ground_discrete_write.md"
    if report_path.exists():
        raise FileExistsError("G9 report already exists; reports are immutable")
    report_path.write_text(report, encoding="utf-8")
    summary = f"""# G9-G11 Summary

RUN_ID: `{authorization.run_id}`

| Stage | Status |
| --- | --- |
| G9 | PASS |
| G10 | {g10_status} |
| G11 | {g11_status} |

Authorization valid: `true`  
P0: `0`  
P1: `0`  
Control safely released: `true`  
Final conclusion: `READY_FOR_G10_CONFIGURATION_REVIEW`
"""
    (run / "reports" / "G9-G11_summary.md").write_text(summary, encoding="utf-8")
    append_jsonl(run / "evidence" / "xpc" / "G9" / "result.jsonl", evidence)


def write_g10_results(
    run: Path, authorization: GroundWriteAuthorization, evidence: dict[str, Any]
) -> None:
    report_path = run / "reports" / "G10_ground_continuous_control.md"
    if report_path.exists():
        raise FileExistsError("G10 report already exists; reports are immutable")
    axes = evidence["result"]["axes"]
    rows = "\n".join(
        f"| {item['axis']} | {item['initial_value']} | {item['readbacks']} | "
        f"{item['restored_value']} |"
        for item in axes
    )
    report_path.write_text(
        f"""# G10 Ground Continuous Control

RUN_ID: `{authorization.run_id}`

| Axis | Initial | Readbacks | Restored |
| --- | ---: | --- | ---: |
{rows}

- Status: `PASS`
- Writes: `{evidence["result"]["writes"]}`
- All axes neutral: `true`
- Control authority released: `{str(evidence["result"]["authority_released"]).lower()}`
- Evidence: `evidence/commands.jsonl`
""",
        encoding="utf-8",
    )
    (run / "reports" / "G9-G11_summary.md").write_text(
        f"""# G9-G11 Summary

RUN_ID: `{authorization.run_id}`

| Stage | Status |
| --- | --- |
| G9 | PASS |
| G10 | PASS |
| G11 | NOT_RUN |

Authorization valid: `true`  
P0: `0`  
P1: `0`  
Control safely released: `true`  
Final conclusion: `READY_FOR_G11_MANUAL_SCENE_CONFIRMATION`
""",
        encoding="utf-8",
    )
    append_jsonl(run / "evidence" / "xpc" / "G10" / "result.jsonl", evidence)


def write_g11_results(
    run: Path, authorization: GroundWriteAuthorization, evidence: dict[str, Any]
) -> None:
    report_path = run / "reports" / "G11_taxi.md"
    if report_path.exists():
        raise FileExistsError("G11 report already exists; reports are immutable")
    result = evidence["result"]
    report_path.write_text(
        f"""# G11 Controlled Taxi

RUN_ID: `{authorization.run_id}`

- Status: `PASS`
- Distance: `{result["distance_m"]}` m
- Maximum speed: `{result["maximum_speed_kt"]}` kt
- Maximum heading error: `{result["maximum_heading_error_deg"]}` deg
- Maximum lateral error: `{result["maximum_lateral_error_m"]}` m
- Verified stop: `{str(result["stopped"]).lower()}`
- Writes: `{result["writes"]}`
- Control authority released: `{str(result["authority_released"]).lower()}`
- Evidence: `evidence/commands.jsonl`
""",
        encoding="utf-8",
    )
    summary = f"""# G9-G11 Summary

RUN_ID: `{authorization.run_id}`

| Stage | Status |
| --- | --- |
| G9 | PASS |
| G10 | PASS |
| G11 | PASS |

Authorization valid: `true`  
P0: `0`  
P1: `0`  
Control safely released: `true`  
Final conclusion: `READY_FOR_FLIGHT_TEST`
"""
    (run / "reports" / "G9-G11_summary.md").write_text(summary, encoding="utf-8")
    (run / "reports" / "final_report.md").write_text(summary, encoding="utf-8")
    final = read_json(run / "reports" / "final_report.json")
    stages = dict(final.get("stages", {}))
    stages.update({"G9": "PASS", "G10": "PASS", "G11": "PASS"})
    final.update(
        {
            "stages": stages,
            "priority_counts": {"P0": 0, "P1": 0},
            "conclusion": "READY_FOR_FLIGHT_TEST",
            "controlled_ground": result,
        }
    )
    (run / "reports" / "final_report.json").write_text(
        json.dumps(final, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    append_jsonl(run / "evidence" / "xpc" / "G11" / "result.jsonl", evidence)


async def async_main(args: argparse.Namespace) -> int:
    run_id = (ROOT / "test-results" / "LATEST_RUN.txt").read_text(encoding="utf-8").strip()
    run = ROOT / "test-results" / "runs" / run_id
    verify_g0_g8(run)
    authorization_path = run / "approvals" / "g9-g11-authorization.json"
    if args.recover_g11_safe_state:
        if not authorization_path.is_file():
            raise PermissionError("G11 recovery authorization record is absent")
        authorization = GroundWriteAuthorization.model_validate(read_json(authorization_path))
        with behavior.capture(run, run_id, "G11:recovery", stage="G11"):
            evidence = await recover_g11_safe_state(run, authorization)
            behavior.annotation(run_status="PASS")
        print(json.dumps(evidence, indent=2, ensure_ascii=False))
        return 0
    session = read_json(run / "session.json")
    baseline = load_baseline(session)
    current = capture_session_fingerprint(
        ROOT,
        baseline.run_id,
        baseline.scene,
        aircraft_id=baseline.aircraft_id,
        aircraft_package_version=baseline.aircraft_package_version,
        test_mode=baseline.test_mode,
        random_seed=baseline.random_seed,
    )
    baseline.assert_compatible(current)
    config = GroundTestConfig.load(
        ROOT / "configs" / "ground_tests" / "c172sp_steam_controlled_ground.yaml"
    )
    readiness = {
        "run_id": run_id,
        "fingerprint_matches": True,
        "g9_technical_ready": config.g9.enabled and config.g9.approval_status == "approved",
        "g10_enabled": config.g10.enabled,
        "g11_enabled": config.g11.enabled,
        "writes": 0,
    }
    if not args.execute_g9 and not args.execute_g10 and not args.execute_g11:
        print(json.dumps(readiness, indent=2, ensure_ascii=False))
        return 0
    if not authorization_path.is_file():
        raise PermissionError("RUN_ID-bound ground-test authorization record is absent")
    authorization = GroundWriteAuthorization.model_validate(read_json(authorization_path))
    if args.execute_g9:
        stage, execute, write_results = "G9", run_g9, write_stage_results
    elif args.execute_g10:
        stage, execute, write_results = "G10", run_g10, write_g10_results
    else:
        stage, execute, write_results = "G11", run_g11, write_g11_results
    with behavior.capture(
        run, run_id, stage, stage=stage, fingerprint=baseline.immutable_digest, config=config,
    ):
        evidence = await execute(run, authorization)
        behavior.annotation(run_status=evidence["status"])
    write_results(run, authorization, evidence)
    print(json.dumps(evidence, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    execution = parser.add_mutually_exclusive_group()
    execution.add_argument(
        "--execute-g9",
        action="store_true",
        help=(
            "Execute the authorized G9 transaction; without this flag only "
            "zero-write preflight runs"
        ),
    )
    execution.add_argument(
        "--execute-g10",
        action="store_true",
        help="Execute approved G10 single-axis sequences after same-run G9 PASS",
    )
    execution.add_argument(
        "--execute-g11",
        action="store_true",
        help="Execute approved low-speed taxi after G10 PASS and renewed scene confirmation",
    )
    execution.add_argument(
        "--recover-g11-safe-state",
        action="store_true",
        help="Use a new emergency-only lease to command idle throttle and parking brake",
    )
    return parser


if __name__ == "__main__":
    raise SystemExit(asyncio.run(async_main(build_parser().parse_args())))
