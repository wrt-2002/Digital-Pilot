from __future__ import annotations

import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import fmean
from typing import Any

from digital_pilot.full_mission import FullMissionConfig, MissionPhaseState
from digital_pilot.roll_metrics import analyze_roll_records

TRACKING_FIELDS = (
    "pitch_error_deg",
    "roll_error_deg",
    "heading_error_deg",
    "airspeed_error_kt",
    "altitude_error_ft",
)
CONTROL_AXES = ("pitch", "roll", "yaw", "throttle")
ROLL_DIAGNOSTIC_FIELDS = (
    "active", "composition", "reference_deg", "actual_deg", "error_deg",
    "roll_rate_deg_s", "sideslip_deg", "raw_force_n", "limited_force_n",
    "mapped_command", "requested_command", "final_command", "authority",
    "command_rate_per_s", "command_acceleration_per_s2", "force_limit_hit",
    "continuous_force_limit_s", "configuration_hash", "calibration_id",
)
HESS_DIAGNOSTIC_FIELDS = (
    "hess_raw_pilot_output_n",
    "hess_limited_pilot_output_n",
    "hess_force_limit_hit",
    "hess_force_clipped_n",
    "hess_pitch_requested_before_limits",
    "hess_mapped_pitch",
    "hess_pitch_amplitude_limit_hit",
    "hess_pitch_rate_limit_hit",
    "hess_scheduled_authority_fraction",
    "hess_applied_authority_fraction",
    "hess_authority_scaled_pitch",
    "hess_pitch_residual",
    "hess_residual_limit_hit",
    "final_pitch_before_limits",
    "final_pitch_amplitude_limit_hit",
    "final_pitch_rate_limit_hit",
    "final_pitch_before_acceleration_limit",
    "final_pitch_acceleration_limit_hit",
    "final_pitch_rate_requested_per_s",
    "final_pitch_rate_after_rate_limit_per_s",
    "final_pitch_rate_per_s",
    "final_pitch_acceleration_per_s2",
    "final_pitch_command",
    "hess_continuous_force_limit_s",
    "hess_maximum_continuous_force_limit_s",
    "hess_force_limit_warning",
)
LIFECYCLE_CONTROL_MODELS = {"mission_stage_release", "mission_abort"}
FULL_FLOW_PHASES = (
    MissionPhaseState.TAKEOFF_ROLL.value,
    MissionPhaseState.ROTATE.value,
    MissionPhaseState.INITIAL_CLIMB.value,
    MissionPhaseState.CLIMB.value,
    MissionPhaseState.LEVEL_OFF.value,
    MissionPhaseState.CRUISE.value,
    MissionPhaseState.RETURN.value,
    MissionPhaseState.DESCENT.value,
    MissionPhaseState.APPROACH.value,
    MissionPhaseState.FLARE.value,
    MissionPhaseState.TOUCHDOWN.value,
    MissionPhaseState.ROLLOUT.value,
    MissionPhaseState.STOP.value,
    MissionPhaseState.AFTER_LANDING.value,
    MissionPhaseState.SHUTDOWN.value,
    MissionPhaseState.COMPLETE.value,
)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            value = json.loads(stripped)
            if not isinstance(value, dict):
                raise ValueError(f"Audit line {line_number} is not an object")
            records.append(value)
    if not records:
        raise ValueError("Mission audit contains no records")
    return records


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _absolute_error_stats(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"samples": 0, "mean_abs": None, "rmse": None, "max_abs": None}
    absolute = [abs(value) for value in values]
    return {
        "samples": len(values),
        "mean_abs": fmean(absolute),
        "rmse": math.sqrt(fmean(value * value for value in values)),
        "max_abs": max(absolute),
    }


def _duration_s(records: list[dict[str, Any]]) -> float:
    times = [
        value
        for record in records
        if (value := _finite(record.get("simulator_time_s"))) is not None
    ]
    return 0.0 if len(times) < 2 else max(times) - min(times)


def _is_tracking_control_record(record: dict[str, Any]) -> bool:
    if record.get("event_type") != "control_write":
        return False
    control = record.get("control")
    return not (
        isinstance(control, dict)
        and control.get("control_model_id") in LIFECYCLE_CONTROL_MODELS
    )


def _control_axis_metrics(records: list[dict[str, Any]], axis: str) -> dict[str, Any]:
    values: list[tuple[float, float]] = []
    for record in records:
        control = record.get("control")
        if not isinstance(control, dict):
            continue
        command = _finite(control.get(axis))
        time_s = _finite(record.get("simulator_time_s"))
        if command is not None and time_s is not None:
            values.append((time_s, command))
    if not values:
        return {
            "samples": 0,
            "rms": None,
            "max_abs": None,
            "total_variation": None,
            "max_slew_per_s": None,
            "normalized_saturation_fraction": None,
        }
    commands = [value for _, value in values]
    deltas = [
        abs(current - previous) for previous, current in zip(commands, commands[1:], strict=False)
    ]
    slews = [
        abs(current_value - previous_value) / (current_time - previous_time)
        for (previous_time, previous_value), (current_time, current_value) in zip(
            values, values[1:], strict=False
        )
        if current_time > previous_time
    ]
    return {
        "samples": len(commands),
        "rms": math.sqrt(fmean(value * value for value in commands)),
        "max_abs": max(abs(value) for value in commands),
        "total_variation": sum(deltas),
        "max_slew_per_s": max(slews, default=0.0),
        "normalized_saturation_fraction": sum(abs(value) >= 0.999 for value in commands)
        / len(commands),
    }


def _phase_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        phase = record.get("phase")
        if isinstance(phase, str):
            grouped[phase].append(record)
    result: dict[str, Any] = {}
    for phase, phase_records in grouped.items():
        samples = [record for record in phase_records if _is_tracking_control_record(record)]
        tracking: dict[str, Any] = {}
        for field in TRACKING_FIELDS:
            values: list[float] = []
            for record in samples:
                sample = record.get("control_sample")
                if isinstance(sample, dict):
                    value = _finite(sample.get(field))
                    if value is not None:
                        values.append(value)
            # Older Hess evidence predates full state capture but retains pitch error.
            if field == "pitch_error_deg" and not values:
                for record in samples:
                    control = record.get("control")
                    metadata = control.get("metadata") if isinstance(control, dict) else None
                    if isinstance(metadata, dict):
                        value = _finite(metadata.get("tracking_error_deg"))
                        if value is not None:
                            values.append(value)
            tracking[field] = _absolute_error_stats(values)
        workload_values = [
            value
            for record in phase_records
            if record.get("event_type") == "cognitive_cycle"
            and isinstance((trace := record.get("cognitive_trace")), dict)
            and (value := _finite(trace.get("workload"))) is not None
        ]
        result[phase] = {
            "duration_s": _duration_s(phase_records),
            "control_samples": len(samples),
            "tracking": tracking,
            "control": {axis: _control_axis_metrics(samples, axis) for axis in CONTROL_AXES},
            "workload_mean": fmean(workload_values) if workload_values else None,
            "workload_max": max(workload_values) if workload_values else None,
        }
    return result


def _check(
    check_id: str,
    description: str,
    observed: float | None,
    comparator: str,
    limit: float,
    unit: str,
) -> dict[str, Any]:
    passed: bool | None
    if observed is None:
        passed = None
    elif comparator == "<=":
        passed = observed <= limit
    elif comparator == ">=":
        passed = observed >= limit
    else:
        raise ValueError(f"Unsupported comparator: {comparator}")
    return {
        "id": check_id,
        "description": description,
        "observed": observed,
        "comparator": comparator,
        "limit": limit,
        "unit": unit,
        "passed": passed,
    }


def _maximum(samples: list[dict[str, Any]], field: str, *, absolute: bool = False) -> float | None:
    values = [value for sample in samples if (value := _finite(sample.get(field))) is not None]
    if absolute:
        values = [abs(value) for value in values]
    return max(values) if values else None


def _minimum(samples: list[dict[str, Any]], field: str) -> float | None:
    values = [value for sample in samples if (value := _finite(sample.get(field))) is not None]
    return min(values) if values else None


def _acceptance_checks(
    records: list[dict[str, Any]], config: FullMissionConfig
) -> list[dict[str, Any]]:
    samples_by_phase: dict[str, list[dict[str, Any]]] = defaultdict(list)
    airborne: list[dict[str, Any]] = []
    for record in records:
        sample = record.get("control_sample")
        phase = record.get("phase")
        if not isinstance(sample, dict) or not isinstance(phase, str):
            continue
        samples_by_phase[phase].append(sample)
        if sample.get("on_ground") is False:
            airborne.append(sample)
    takeoff = [
        *samples_by_phase[MissionPhaseState.TAKEOFF_ROLL.value],
        *samples_by_phase[MissionPhaseState.ROTATE.value],
    ]
    approach = samples_by_phase[MissionPhaseState.APPROACH.value]
    cruise = samples_by_phase[MissionPhaseState.CRUISE.value]
    targets = config.targets
    checks = [
        _check(
            "takeoff.cross_track",
            "起飞滑跑最大跑道横向偏差",
            _maximum(takeoff, "runway_cross_track_m", absolute=True),
            "<=",
            targets.maximum_takeoff_cross_track_m,
            "m",
        ),
        _check(
            "takeoff.heading",
            "起飞滑跑最大航向误差",
            _maximum(takeoff, "heading_error_deg", absolute=True),
            "<=",
            targets.maximum_runway_heading_error_deg,
            "deg",
        ),
        _check(
            "airborne.minimum_airspeed",
            "空中最小有效空速",
            _minimum(airborne, "actual_airspeed_kt"),
            ">=",
            targets.minimum_airborne_airspeed_kt,
            "kt",
        ),
        _check(
            "airborne.maximum_airspeed",
            "空中最大有效空速",
            _maximum(airborne, "actual_airspeed_kt"),
            "<=",
            targets.maximum_normal_airspeed_kt,
            "kt",
        ),
        _check(
            "airborne.bank",
            "空中最大坡度",
            _maximum(airborne, "actual_roll_deg", absolute=True),
            "<=",
            targets.maximum_bank_deg,
            "deg",
        ),
        _check(
            "airborne.sink",
            "空中最大下降率",
            (
                None
                if (minimum_vs := _minimum(airborne, "vertical_speed_fpm")) is None
                else max(0.0, -minimum_vs)
            ),
            "<=",
            targets.maximum_airborne_sink_fpm,
            "fpm",
        ),
        _check(
            "cruise.altitude",
            "巡航最大高度误差",
            _maximum(cruise, "altitude_error_ft", absolute=True),
            "<=",
            targets.level_tolerance_ft,
            "ft",
        ),
        _check(
            "cruise.vertical_speed",
            "巡航最大垂直速度",
            _maximum(cruise, "vertical_speed_fpm", absolute=True),
            "<=",
            targets.level_vertical_speed_fpm,
            "fpm",
        ),
        _check(
            "approach.cross_track",
            "进近最大跑道横向偏差",
            _maximum(approach, "runway_cross_track_m", absolute=True),
            "<=",
            targets.maximum_approach_cross_track_m,
            "m",
        ),
        _check(
            "approach.airspeed",
            "进近最大空速误差",
            _maximum(approach, "airspeed_error_kt", absolute=True),
            "<=",
            10.0,
            "kt",
        ),
        _check(
            "approach.sink",
            "进近最大下降率",
            (
                None
                if (approach_vs := _minimum(approach, "vertical_speed_fpm")) is None
                else max(0.0, -approach_vs)
            ),
            "<=",
            targets.maximum_approach_sink_fpm,
            "fpm",
        ),
    ]
    return checks


def analyze_mission_audit(
    audit_path: Path,
    config: FullMissionConfig,
    *,
    mission_status: str | None = None,
) -> dict[str, Any]:
    """Summarize one immutable mission audit without changing simulator state."""

    records = _read_jsonl(audit_path)
    all_control_records = [
        record for record in records if record.get("event_type") == "control_write"
    ]
    control_records = [
        record for record in all_control_records if _is_tracking_control_record(record)
    ]
    state_records = [
        record for record in control_records if isinstance(record.get("control_sample"), dict)
    ]
    phases = list(
        dict.fromkeys(
            str(record["phase"]) for record in records if isinstance(record.get("phase"), str)
        )
    )
    model_ids = sorted(
        {
            str(control["control_model_id"])
            for record in control_records
            if isinstance((control := record.get("control")), dict)
            and isinstance(control.get("control_model_id"), str)
        }
    )
    checks = _acceptance_checks(records, config)
    evaluated_checks = [check for check in checks if check["passed"] is not None]
    failed_checks = [check for check in evaluated_checks if check["passed"] is False]
    missing_phases = [phase for phase in FULL_FLOW_PHASES if phase not in phases]
    hess_records = [
        record
        for record in control_records
        if isinstance((control := record.get("control")), dict)
        and control.get("control_model_id") == "hess"
    ]
    raw_forces: list[float] = []
    limited_forces: list[float] = []
    force_limit_hits: list[bool] = []
    pitch_amplitude_limit_hits: list[bool] = []
    pitch_rate_limit_hits: list[bool] = []
    final_amplitude_limit_hits: list[bool] = []
    final_rate_limit_hits: list[bool] = []
    final_acceleration_limit_hits: list[bool] = []
    applied_authorities: list[float] = []
    maximum_continuous_force_limit_s = 0.0
    current_continuous_force_limit_s = 0.0
    previous_limit_time_s: float | None = None
    previous_force_limit_hit = False
    phase_force_limits: dict[str, list[bool]] = defaultdict(list)
    calibration_ids: set[str] = set()
    compositions: set[str] = set()
    for record in hess_records:
        control = record.get("control")
        metadata = control.get("metadata") if isinstance(control, dict) else None
        if not isinstance(metadata, dict):
            continue
        state = metadata.get("hess_state")
        state_dict = state if isinstance(state, dict) else {}
        force = _finite(state_dict.get("unconstrained_pilot_output_n"))
        if force is None:
            force = _finite(metadata.get("hess_raw_pilot_output_n"))
        if force is not None:
            raw_forces.append(force)
        limited = _finite(metadata.get("hess_limited_pilot_output_n"))
        if limited is None:
            limited = _finite(state_dict.get("total_pilot_output_n"))
        if limited is not None:
            limited_forces.append(limited)
        explicit_force_hit = metadata.get("hess_force_limit_hit")
        if isinstance(explicit_force_hit, bool):
            force_hit = explicit_force_hit
        else:
            state_force_hit = state_dict.get("pilot_output_limit_hit")
            force_hit = (
                state_force_hit
                if isinstance(state_force_hit, bool)
                else limited is not None and abs(limited) >= 1.499
            )
        force_limit_hits.append(force_hit)
        phase = record.get("phase")
        if isinstance(phase, str):
            phase_force_limits[phase].append(force_hit)
        time_s = _finite(record.get("monotonic_s"))
        if time_s is None:
            time_s = _finite(record.get("simulator_time_s"))
        if force_hit:
            if (
                previous_force_limit_hit
                and time_s is not None
                and previous_limit_time_s is not None
            ):
                current_continuous_force_limit_s += max(
                    0.0,
                    min(1.0, time_s - previous_limit_time_s),
                )
            maximum_continuous_force_limit_s = max(
                maximum_continuous_force_limit_s,
                current_continuous_force_limit_s,
            )
        else:
            current_continuous_force_limit_s = 0.0
        previous_limit_time_s = time_s
        previous_force_limit_hit = force_hit
        reported_continuous = _finite(
            metadata.get("hess_maximum_continuous_force_limit_s")
        )
        if reported_continuous is not None:
            maximum_continuous_force_limit_s = max(
                maximum_continuous_force_limit_s,
                reported_continuous,
            )
        for field, destination in (
            ("hess_pitch_amplitude_limit_hit", pitch_amplitude_limit_hits),
            ("hess_pitch_rate_limit_hit", pitch_rate_limit_hits),
            ("final_pitch_amplitude_limit_hit", final_amplitude_limit_hits),
            ("final_pitch_rate_limit_hit", final_rate_limit_hits),
            ("final_pitch_acceleration_limit_hit", final_acceleration_limit_hits),
        ):
            value = metadata.get(field)
            if isinstance(value, bool):
                destination.append(value)
        authority = _finite(metadata.get("hess_applied_authority_fraction"))
        if authority is not None:
            applied_authorities.append(authority)
        calibration = metadata.get("calibration_id")
        if isinstance(calibration, str) and calibration:
            calibration_ids.add(calibration)
        composition = metadata.get("pitch_composition")
        if isinstance(composition, str):
            compositions.add(composition)
    full_flow_complete = not missing_phases
    completeness = len(state_records) / len(control_records) if control_records else 0.0
    if (
        mission_status == "PASS"
        and full_flow_complete
        and not failed_checks
        and completeness == 1.0
    ):
        verdict = "PASS"
    elif not control_records:
        verdict = "NO_CONTROL_DATA"
    elif completeness < 1.0:
        verdict = "INSUFFICIENT_STATE_DATA"
    else:
        verdict = "PARTIAL_OR_FAILED"
    return {
        "schema_version": "1.2",
        "run_id": records[0].get("run_id"),
        "stage": records[0].get("stage"),
        "mission_status": mission_status,
        "verdict": verdict,
        "audit_path": str(audit_path),
        "control_model_ids": model_ids,
        "control_samples": len(control_records),
        "lifecycle_control_writes": len(all_control_records) - len(control_records),
        "state_samples": len(state_records),
        "state_capture_completeness": completeness,
        "duration_s": _duration_s(records),
        "phases_observed": phases,
        "full_flow_complete": full_flow_complete,
        "missing_full_flow_phases": missing_phases,
        "phase_metrics": _phase_metrics(records),
        "acceptance_checks": checks,
        "acceptance_summary": {
            "evaluated": len(evaluated_checks),
            "passed": len(evaluated_checks) - len(failed_checks),
            "failed": len(failed_checks),
            "not_evaluated": len(checks) - len(evaluated_checks),
        },
        "hess_roll": analyze_roll_records(records),
        "hess": {
            "samples": len(hess_records),
            "calibration_ids": sorted(calibration_ids),
            "pitch_compositions": sorted(compositions),
            "raw_force_rms_n": (
                math.sqrt(fmean(value * value for value in raw_forces)) if raw_forces else None
            ),
            "raw_force_max_abs_n": max((abs(value) for value in raw_forces), default=None),
            "limited_force_rms_n": (
                math.sqrt(fmean(value * value for value in limited_forces))
                if limited_forces
                else None
            ),
            "force_limit_hit_fraction": (
                sum(force_limit_hits) / len(force_limit_hits)
                if force_limit_hits
                else None
            ),
            "maximum_continuous_force_limit_s": (
                maximum_continuous_force_limit_s if force_limit_hits else None
            ),
            "force_limit_health": (
                "PASS"
                if force_limit_hits
                and sum(force_limit_hits) / len(force_limit_hits) <= 0.10
                and maximum_continuous_force_limit_s <= 1.0
                else "NEEDS_RECALIBRATION"
                if force_limit_hits
                else "N/A"
            ),
            "phase_force_limit_hit_fraction": {
                phase: sum(values) / len(values)
                for phase, values in phase_force_limits.items()
            },
            "pitch_amplitude_limit_hit_fraction": (
                sum(pitch_amplitude_limit_hits) / len(pitch_amplitude_limit_hits)
                if pitch_amplitude_limit_hits
                else None
            ),
            "pitch_rate_limit_hit_fraction": (
                sum(pitch_rate_limit_hits) / len(pitch_rate_limit_hits)
                if pitch_rate_limit_hits
                else None
            ),
            "final_amplitude_limit_hit_fraction": (
                sum(final_amplitude_limit_hits) / len(final_amplitude_limit_hits)
                if final_amplitude_limit_hits
                else None
            ),
            "final_rate_limit_hit_fraction": (
                sum(final_rate_limit_hits) / len(final_rate_limit_hits)
                if final_rate_limit_hits
                else None
            ),
            "final_acceleration_limit_hit_fraction": (
                sum(final_acceleration_limit_hits) / len(final_acceleration_limit_hits)
                if final_acceleration_limit_hits
                else None
            ),
            "authority_fraction_mean": (
                fmean(applied_authorities) if applied_authorities else None
            ),
            "authority_fraction_max": max(applied_authorities, default=None),
        },
    }


def _format_number(value: object) -> str:
    numeric = _finite(value)
    return "—" if numeric is None else f"{numeric:.3f}"


def render_mission_metrics_markdown(report: dict[str, Any]) -> str:
    summary = report["acceptance_summary"]
    lines = [
        "# HESS 全任务控制指标",
        "",
        f"- RUN_ID: `{report.get('run_id')}`",
        f"- 阶段: `{report.get('stage')}`",
        f"- 任务状态: `{report.get('mission_status')}`",
        f"- 指标结论: `{report.get('verdict')}`",
        f"- 控制模型: `{', '.join(report['control_model_ids'])}`",
        f"- 控制样本: `{report['control_samples']}`",
        f"- 状态绑定完整率: `{report['state_capture_completeness']:.1%}`",
        f"- 仿真时长: `{report['duration_s']:.2f} s`",
        f"- 全流程阶段覆盖: `{'是' if report['full_flow_complete'] else '否'}`",
        "",
        "## 门限检查",
        "",
        "| 指标 | 实测 | 判据 | 结果 |",
        "|---|---:|---:|:---:|",
    ]
    for check in report["acceptance_checks"]:
        passed = check["passed"]
        result = "PASS" if passed is True else "FAIL" if passed is False else "N/A"
        lines.append(
            f"| {check['description']} | {_format_number(check['observed'])} {check['unit']} "
            f"| {check['comparator']} {_format_number(check['limit'])} {check['unit']} | {result} |"
        )
    lines.extend(
        [
            "",
            f"门限共评估 {summary['evaluated']} 项：{summary['passed']} PASS，"
            f"{summary['failed']} FAIL，{summary['not_evaluated']} 项因阶段/状态数据不足未评估。",
            "",
            "## 分阶段跟踪品质",
            "",
            "| 阶段 | 时长(s) | 样本 | 俯仰RMSE(°) | 航向RMSE(°) | 空速RMSE(kt) | 高度RMSE(ft) |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for phase, metrics in report["phase_metrics"].items():
        tracking = metrics["tracking"]
        lines.append(
            f"| {phase} | {metrics['duration_s']:.2f} | {metrics['control_samples']} | "
            f"{_format_number(tracking['pitch_error_deg']['rmse'])} | "
            f"{_format_number(tracking['heading_error_deg']['rmse'])} | "
            f"{_format_number(tracking['airspeed_error_kt']['rmse'])} | "
            f"{_format_number(tracking['altitude_error_ft']['rmse'])} |"
        )
    lateral = report.get("hess_roll", {})
    lines.extend(["", "## Hess 滚转通道", "",
                  f"诊断状态：`{lateral.get('status', 'NOT_EVALUATED')}`。"
                  "影子模式单独统计，不作为滚转闭环验证结果。"])
    for mode, metrics in lateral.get("by_composition", {}).items():
        lines.append(
            f"- {mode}：时长 {_format_number(metrics['observed_duration_s'])} s，"
            f"坡度 RMSE {_format_number(metrics['bank_error_rmse_deg'])}°，"
            f"操纵力限幅时间占比 {_format_number(metrics['force_limit_time_fraction'])}。"
        )
    hess = report["hess"]
    lines.extend(
        [
            "",
            "## HESS 通道",
            "",
            f"- HESS 样本: `{hess['samples']}`",
            f"- 标定记录: `{', '.join(hess['calibration_ids']) or '未记录'}`",
            f"- 俯仰组合方式: `{', '.join(hess['pitch_compositions']) or '未记录'}`",
            f"- 限幅前操纵力 RMS: `{_format_number(hess['raw_force_rms_n'])} N`",
            f"- 限幅前操纵力最大绝对值: `{_format_number(hess['raw_force_max_abs_n'])} N`",
            f"- 限幅后操纵力 RMS: `{_format_number(hess['limited_force_rms_n'])} N`",
            f"- 操纵力限幅占比: `{_format_number(hess['force_limit_hit_fraction'])}`",
            f"- 最大连续限幅时长: "
            f"`{_format_number(hess['maximum_continuous_force_limit_s'])} s`",
            f"- 标定健康度: `{hess['force_limit_health']}`",
            f"- HESS 平均控制权限: "
            f"`{_format_number(hess['authority_fraction_mean'])}`",
            f"- 最终指令速率限幅占比: "
            f"`{_format_number(hess['final_rate_limit_hit_fraction'])}`",
            f"- 最终指令加速度限幅占比: "
            f"`{_format_number(hess['final_acceleration_limit_hit_fraction'])}`",
        ]
    )
    phase_force_limits = hess["phase_force_limit_hit_fraction"]
    if phase_force_limits:
        lines.extend(
            [
                "",
                "### 分阶段操纵力限幅",
                "",
                "| 阶段 | 限幅占比 |",
                "|---|---:|",
                *[
                    f"| {phase} | {fraction:.2%} |"
                    for phase, fraction in phase_force_limits.items()
                ],
            ]
        )
    missing = report["missing_full_flow_phases"]
    if missing:
        lines.extend(["", f"未覆盖全流程阶段：`{', '.join(missing)}`。"])
    if report["state_capture_completeness"] < 1.0:
        lines.extend(
            [
                "",
                "注意：该证据由旧版日志生成，未在每条控制记录中绑定完整飞机状态；"
                "俯仰/HESS 与指令指标可用，其余状态跟踪指标不能追溯性补算。",
            ]
        )
    lines.extend(
        [
            "",
            "本报告仅用于 X-Plane 仿真研究，不构成真实航空器控制或适航结论。",
            "",
        ]
    )
    return "\n".join(lines)


def write_mission_metrics(
    audit_path: Path,
    config: FullMissionConfig,
    output_directory: Path,
    *,
    mission_status: str | None = None,
) -> dict[str, Any]:
    report = analyze_mission_audit(audit_path, config, mission_status=mission_status)
    output_directory.mkdir(parents=True, exist_ok=True)
    (output_directory / "control_metrics.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output_directory / "control_metrics.md").write_text(
        render_mission_metrics_markdown(report), encoding="utf-8"
    )
    records = _read_jsonl(audit_path)
    columns = [
        "simulator_time_s",
        "phase",
        "control_model_id",
        *CONTROL_AXES,
        *HESS_DIAGNOSTIC_FIELDS,
        *(f"roll_{field}" for field in ROLL_DIAGNOSTIC_FIELDS),
        "roll_raw_target_deg",
        "roll_cross_track_m",
        "target_roll_deg",
        "actual_roll_deg",
        "target_pitch_deg",
        "actual_pitch_deg",
        *TRACKING_FIELDS,
        "actual_airspeed_kt",
        "actual_altitude_ft",
        "vertical_speed_fpm",
        "runway_along_m",
        "runway_cross_track_m",
        "on_ground",
    ]
    with (output_directory / "control_timeseries.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for record in records:
            if record.get("event_type") != "control_write":
                continue
            control = record.get("control")
            sample = record.get("control_sample")
            control_dict = control if isinstance(control, dict) else {}
            metadata = control_dict.get("metadata")
            metadata_dict = metadata if isinstance(metadata, dict) else {}
            sample_dict = sample if isinstance(sample, dict) else {}
            row: dict[str, object] = {
                "simulator_time_s": record.get("simulator_time_s"),
                "phase": record.get("phase"),
                "control_model_id": control_dict.get("control_model_id"),
            }
            row.update({axis: control_dict.get(axis) for axis in CONTROL_AXES})
            row.update(
                {field: metadata_dict.get(field) for field in HESS_DIAGNOSTIC_FIELDS}
            )
            row.update({field: sample_dict.get(field) for field in columns if field in sample_dict})
            lateral = metadata_dict.get("hess_roll")
            if isinstance(lateral, dict):
                row.update({f"roll_{key}": lateral.get(key) for key in ROLL_DIAGNOSTIC_FIELDS})
                reference = lateral.get("guidance")
                if isinstance(reference, dict):
                    row["roll_raw_target_deg"] = reference.get("raw_deg")
                    row["roll_cross_track_m"] = reference.get("cross_track_m")
            writer.writerow(row)
    return report
