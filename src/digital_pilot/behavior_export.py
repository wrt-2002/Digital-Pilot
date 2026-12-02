"""Offline projection of versioned behavior events into analysis tables."""

from __future__ import annotations

import csv
import json
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from uuid import uuid4

from digital_pilot.behavior import _io_path

SCHEMA_V1 = 1

FILES = {
    "task": "tasks.csv",
    "discrete": "discrete_actions.csv",
    "continuous": "continuous_controls.csv",
    "cognition": "cognition.csv",
}
COMMON_COLUMNS = (
    "run_id", "capture_id", "name", "span_id", "parent_id", "phase_id", "start_sequence",
    "end_sequence", "status", "start_monotonic_ns", "end_monotonic_ns", "duration_wall_s",
    "start_simulator_s", "end_simulator_s", "start_clock_segment", "end_clock_segment",
    "start_clock_status", "end_clock_status", "duration_active_sim_s", "start_sample_sequence",
    "end_sample_sequence", "start_model_clock", "end_model_clock", "start_model_ms",
    "end_model_ms", "duration_model_ms", "timing_basis", "source", "reason",
)
TABLE_COLUMNS = {
    "task": ("task_kind", "run_status", "entrypoint"),
    "discrete": (
        "origin", "action_id", "attempt", "target", "actual", "sent", "first_send_ns",
        "last_send_ns", "hold_begin_ns", "hold_end_ns", "readback_ns", "rule_event_id",
    ),
    "continuous": (
        "origin", "decision_id", "target_pitch_deg", "target_roll_deg", "target_heading_deg",
        "target_airspeed_kt", "target_altitude_ft", "pitch", "roll", "yaw", "throttle",
        "left_brake", "right_brake", "readback_pitch", "readback_roll", "readback_yaw",
        "readback_throttle", "readback_left_brake", "readback_right_brake", "sent",
        "first_send_ns", "last_send_ns", "readback_ns", "aircraft_state",
    ),
    "cognition": (
        "rule_id", "decision_id", "request_id", "observed_sample_sequence",
        "observed_sample_at_ms", "evidence", "decision", "status_detail", "nominal_duration_ms",
    ),
}


def _duration(
    start: int | float | None, end: int | float | None, factor: float = 1,
) -> float | None:
    if start is None or end is None or end < start:
        return None
    return (end - start) / factor


def _clock_fields(prefix: str, event: dict[str, Any]) -> dict[str, Any]:
    frame = event.get("frame") or {}
    return {
        f"{prefix}_monotonic_ns": event.get("monotonic_ns"),
        f"{prefix}_simulator_s": frame.get("simulator_time_s"),
        f"{prefix}_clock_segment": frame.get("clock_segment"),
        f"{prefix}_clock_status": frame.get("clock_status", "unsampled" if event else None),
        f"{prefix}_sample_sequence": frame.get("sequence"),
        f"{prefix}_model_clock": event.get("model_clock"),
        f"{prefix}_model_ms": event.get("model_time_ms"),
    }


def _row(
    start: dict[str, Any],
    end: dict[str, Any],
    details: list[dict[str, Any]],
    *,
    point: bool,
) -> dict[str, Any]:
    event = start or end
    data = {**start.get("data", {}), **end.get("data", {})}
    for item in details:
        if item["category"] == "detail" and item["name"] == "readback":
            data.update(item["data"])
            data["readback_ns"] = item["monotonic_ns"]
        elif item["name"] in {"hold_begin", "hold_end"}:
            data[f"{item['name']}_ns"] = item["monotonic_ns"]
    packets = [item for item in details if item["category"] == "transport"]
    sent = [item for item in packets if item["name"] == "sent"]
    if packets:
        data.update(
            sent=bool(sent),
            first_send_ns=sent[0]["monotonic_ns"] if sent else None,
            last_send_ns=sent[-1]["monotonic_ns"] if sent else None,
            hold_begin_ns=next(
                (item["monotonic_ns"] for item in sent if item["data"].get("operation") == "begin"),
                data.get("hold_begin_ns"),
            ),
            hold_end_ns=next(
                (item["monotonic_ns"] for item in sent if item["data"].get("operation") == "end"),
                data.get("hold_end_ns"),
            ),
        )
    before, after = start.get("frame") or {}, end.get("frame") or {}
    same_segment = before.get("clock_segment") == after.get("clock_segment")
    model_clock = start.get("model_clock")
    status = data.get("status") if end else ("observed" if point else "missing_end")
    if end and data.get("task_kind") == "run":
        status = data.get("run_status") or status
    if not start:
        status = "missing_start"
    return {
        **data,
        **_clock_fields("start", start),
        **_clock_fields("end", end),
        "run_id": event["run_id"],
        "capture_id": event["capture_id"],
        "name": event["name"],
        "span_id": event.get("span_id") or (event["sequence"] if point else None),
        "parent_id": event.get("parent_id"),
        "phase_id": event.get("phase_id") or (
            event.get("span_id") if data.get("task_kind") == "phase" else None
        ),
        "start_sequence": start.get("sequence"),
        "end_sequence": end.get("sequence"),
        "status": status or "observed",
        "duration_wall_s": _duration(start.get("monotonic_ns"), end.get("monotonic_ns"), 1e9),
        "duration_active_sim_s": (
            _duration(before.get("active_simulator_s"), after.get("active_simulator_s"))
            if same_segment else None
        ),
        "duration_model_ms": (
            _duration(start.get("model_time_ms"), end.get("model_time_ms"))
            if model_clock and model_clock == end.get("model_clock") else None
        ),
        "timing_basis": "point" if point else (
            "model_and_processing" if model_clock else "processing_and_latest_sample"
        ),
        "data": data,
    }


def _csv_value(value: Any) -> Any:
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value


def export_behavior(directory: Path) -> dict[str, Any]:
    """Regenerate CSVs without simulator access, including from an interrupted capture."""
    directory = _io_path(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest["schema_version"] != SCHEMA_V1:
        raise ValueError(f"Unsupported behavior schema version {manifest['schema_version']}")
    pending: dict[int, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
    issues: Counter[str] = Counter()
    counts: Counter[str] = Counter()
    row_counts: Counter[str] = Counter()
    last_sequence = 0
    root_ended = False
    export_id = uuid4().hex
    temporary = {
        category: directory / f".{filename}.{export_id}.tmp"
        for category, filename in FILES.items()
    }
    try:
        with ExitStack() as stack:
            source = stack.enter_context((directory / "events.jsonl").open(encoding="utf-8"))
            writers = {}
            for category, path in temporary.items():
                table = stack.enter_context(path.open("x", encoding="utf-8-sig", newline=""))
                fields = (*COMMON_COLUMNS, *TABLE_COLUMNS[category], "data")
                writer = csv.DictWriter(table, fieldnames=fields)
                writer.writeheader()
                writers[category] = writer

            def write(category: str, row: dict[str, Any]) -> None:
                target = writers[category]
                target.writerow({field: _csv_value(row.get(field)) for field in target.fieldnames})
                row_counts[category] += 1

            for line in source:
                try:
                    event = json.loads(line)
                    seq = event["sequence"]
                    if (
                        event["capture_id"] != manifest["capture_id"]
                        or event["run_id"] != manifest["run_id"]
                        or event["schema_version"] != SCHEMA_V1
                        or seq <= last_sequence
                    ):
                        issues["invalid_event_identity"] += 1
                        continue
                    issues["missing_events"] += seq - last_sequence - 1
                    last_sequence = seq
                    category = event["category"]
                    counts[category] += 1
                    if category == "capture_issue":
                        issues[event["name"]] += 1
                    if category in {"transport", "detail"}:
                        if (parent := pending.get(event.get("parent_id"))) is not None:
                            parent[1].append(event)
                    elif category in FILES:
                        edge = event["edge"]
                        if edge == "begin":
                            pending[event["span_id"]] = (event, [])
                        elif edge == "end":
                            start, related = pending.pop(event["span_id"], ({}, []))
                            if not start:
                                issues["missing_start"] += 1
                            if start.get("data", {}).get("task_kind") == "run":
                                root_ended = True
                            write(category, _row(start, event, related, point=False))
                        else:
                            write(category, _row(event, {}, [], point=True))
                except (ValueError, TypeError, KeyError):
                    issues["unreadable_event"] += 1
            for start, related in pending.values():
                issues["missing_end"] += 1
                write(start["category"], _row(start, {}, related, point=False))
        for category, path in temporary.items():
            path.replace(directory / FILES[category])
    finally:
        for path in temporary.values():
            path.unlink(missing_ok=True)
    if not root_ended:
        issues["missing_run_end"] += 1
    return {
        "issues": {key: count for key, count in issues.items() if count},
        "events_by_category": dict(counts),
        "rows_by_table": {filename: row_counts[category] for category, filename in FILES.items()},
        "run_end_present": root_ended,
    }
