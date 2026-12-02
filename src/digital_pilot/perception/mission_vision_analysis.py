from __future__ import annotations

import csv
import hashlib
import json
import statistics
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from digital_pilot.perception.mission_vision import (
    DEVIATION_KT,
    DISPLAY_DATAREFS,
    MONITOR_PHASES,
    REQUIRED_PHASES,
    RULE_MS,
    SCAN_MS,
    MissionVisionClock,
    MissionVisionFrame,
    MissionVisionMonitor,
)
from digital_pilot.perception.timed_vision import TimedVisionMode, VisionTimingConfig

_ROUTE = ("return.outbound", "return.crosswind", "return.downwind", "return.base", "return.final")


@dataclass
class _Episode:
    phase: str
    visit: int
    start_ms: float
    end_ms: float
    censored: bool = False


def _episodes(frames: list[MissionVisionFrame]) -> tuple[list[_Episode], int]:
    clock = MissionVisionClock()
    episodes = []
    episode = None
    phase = None
    visit = 0
    gaps = 0
    for frame in frames:
        last_ms = clock.ms
        gap = clock.advance(frame)
        if frame.paused:
            continue
        changed = phase != frame.phase
        if gap or changed:
            if gap and (phase in MONITOR_PHASES or frame.phase in MONITOR_PHASES):
                gaps += 1
            if episode is not None:
                episode.end_ms = last_ms if gap else clock.ms
                episode.censored = gap
                episode = None
            visit += 1
            phase = frame.phase
        ias = frame.displayed_ias_kt
        valid = phase in MONITOR_PHASES and ias is not None
        deviated = valid and abs((ias or 0.0) - frame.target_ias_kt) >= DEVIATION_KT
        if deviated and episode is None:
            episode = _Episode(frame.phase.value, visit, clock.ms, clock.ms)
            episodes.append(episode)
        elif not deviated and episode is not None:
            episode.end_ms = clock.ms if valid else last_ms
            episode.censored = not valid
            episode = None
    if episode is not None:
        episode.end_ms = clock.ms
        episode.censored = True
    return episodes, gaps


def _replay(
    frames: list[MissionVisionFrame],
    config: VisionTimingConfig,
    mode: TimedVisionMode,
    *,
    recheck: bool,
) -> list[dict[str, Any]]:
    monitor = MissionVisionMonitor(config, mode, recheck=recheck)
    strategy = "adaptive" if recheck else "paired"
    output = []
    for frame in frames:
        output.extend(monitor.feed(frame))
    output.extend(monitor.finish())
    for event in output:
        event["strategy"] = strategy
    return output


def _stats(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "median": None, "p95": None}
    ordered = sorted(values)
    index = 0.95 * (len(ordered) - 1)
    lower = int(index)
    p95 = ordered[lower] + (index - lower) * (
        ordered[min(lower + 1, len(ordered) - 1)] - ordered[lower]
    )
    return {"n": len(values), "median": statistics.median(values), "p95": p95}


def _latency_summary(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    phases = sorted({row["phase"] for row in observations})
    groups = [
        ("ALL", "ALL"),
        *((phase, "ALL") for phase in phases),
        *sorted({(row["phase"], row["object_id"]) for row in observations}),
    ]
    comparisons = []
    for phase, instrument in groups:
        group = [
            row
            for row in observations
            if phase == "ALL"
            or (row["phase"] == phase and (instrument == "ALL" or row["object_id"] == instrument))
        ]
        by_mode = {}
        delays: dict[str, dict[tuple[int, int, str], float]] = {}
        for mode in ("fixed", "emma"):
            rows = [row for row in group if row["mode"] == mode]
            good = [row for row in rows if row["failure"] is None]
            delays[mode] = {
                (row["visit"], row["slot"], row["object_id"]): row["latency_ms"] for row in good
            }
            by_mode[mode] = {
                "requested": len(rows),
                "failures": dict(
                    Counter(row["failure"] for row in rows if row["failure"] is not None)
                ),
                "latency_ms": _stats(list(delays[mode].values())),
                "sample_age_ms": _stats([row["sample_age_ms"] for row in good]),
            }
        deltas = [
            delays["emma"][key] - delays["fixed"][key]
            for key in delays["fixed"].keys() & delays["emma"].keys()
        ]
        comparisons.append(
            {
                "phase": phase,
                "object_id": instrument,
                **by_mode,
                "delta_emma_minus_fixed_ms": _stats(deltas),
                "faster": sum(d < -1e-6 for d in deltas),
                "slower": sum(d > 1e-6 for d in deltas),
            }
        )
    return comparisons


def _episode_rows(episodes: list[_Episode], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for mode in ("fixed", "emma"):
        decisions = [
            event
            for event in events
            if event["mode"] == mode
            and event["strategy"] == "adaptive"
            and event["event"] == "decision"
        ]
        followups = {
            row["parent_request_id"]: row
            for row in decisions
            if row["parent_request_id"] is not None
        }
        for episode_id, episode in enumerate(episodes, 1):
            detection = next(
                (
                    event
                    for event in decisions
                    if event["status"] == "detected"
                    and event["visit"] == episode.visit
                    and episode.start_ms <= event["sample_at_ms"] <= event["at_ms"] < episode.end_ms
                ),
                None,
            )
            followup = followups.get(detection["request_id"]) if detection else None
            duration = episode.end_ms - episode.start_ms
            rows.append(
                {
                    "episode_id": episode_id,
                    "mode": mode,
                    **asdict(episode),
                    "duration_ms": duration,
                    "duration_class": "transient" if duration < SCAN_MS else "sustained",
                    "detected": detection is not None,
                    "detection_request_id": detection["request_id"] if detection else None,
                    "detection_delay_ms": detection["at_ms"] - episode.start_ms
                    if detection
                    else None,
                    "recheck_delay_ms": (
                        followup["at_ms"] - detection["at_ms"] if followup and detection else None
                    ),
                    "recheck_status": followup["status"] if followup else None,
                }
            )
    return rows


def _decision_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summary = []
    for mode in ("fixed", "emma"):
        for duration_class in ("sustained", "transient"):
            cases = [
                row
                for row in rows
                if row["mode"] == mode
                and row["duration_class"] == duration_class
                and not row["censored"]
            ]
            detected = [row for row in cases if row["detected"]]
            confirmed = sum(row["recheck_status"] == "confirmed" for row in detected)
            summary.append(
                {
                    "mode": mode,
                    "duration_class": duration_class,
                    "episodes": len(cases),
                    "detected": len(detected),
                    "missed": len(cases) - len(detected),
                    "confirmed": confirmed,
                    "confirmation_rate": confirmed / len(detected) if detected else None,
                    "detection_delay_ms": _stats([row["detection_delay_ms"] for row in detected]),
                    "recheck_delay_ms": _stats(
                        [
                            row["recheck_delay_ms"]
                            for row in detected
                            if row["recheck_delay_ms"] is not None
                        ]
                    ),
                }
            )
    return summary


def _write_csv(path: Path, rows: list[dict[str, Any]], columns: tuple[str, ...]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _load_frames(path: Path) -> list[MissionVisionFrame]:
    with path.open(encoding="utf-8") as stream:
        return [MissionVisionFrame.model_validate_json(line) for line in stream if line.strip()]


def _ordered_subset(required: tuple[str, ...], actual: list[str]) -> bool:
    remaining = iter(actual)
    return all(any(item == value for item in remaining) for value in required)


def _capture_status(
    frames: list[MissionVisionFrame], gaps: int, capture: dict[str, Any], config_hash: str
) -> list[str]:
    if capture.get("source") != "xplane":
        return ["engineering_fixture"]
    issues = []
    result = capture.get("result") or {}
    if capture.get("stage") != "G14" and (capture.get("stage"), capture.get("discovery_mode")) != (
        "G12",
        True,
    ):
        issues.append("not_a_full_mission_run")
    if result.get("status") not in {"PASS", "COMPLETED_WITH_DEVIATIONS"}:
        issues.append("mission_not_completed")
    if result.get("final_phase") != "COMPLETE" or not result.get("authority_released"):
        issues.append("mission_endpoint_not_confirmed")
    if (
        capture.get("capture_error")
        or capture.get("dropped_frames")
        or (capture.get("frames") != len(frames))
    ):
        issues.append("capture_incomplete")
    if (
        capture.get("vision_configuration_sha256") != config_hash
        or capture.get("display_datarefs") != DISPLAY_DATAREFS
    ):
        issues.append("visual_provenance_mismatch")
    active = [frame for frame in frames if not frame.paused]
    if not _ordered_subset(REQUIRED_PHASES, [frame.phase.value for frame in active]):
        issues.append("missing_mission_phases")
    if not _ordered_subset(_ROUTE, [frame.waypoint_id or "" for frame in active]):
        issues.append("missing_return_legs")
    if not set(REQUIRED_PHASES).issubset(
        {frame.phase for frame in active if frame.ias_kt is not None}
    ):
        issues.append("missing_display_ias")
    if gaps:
        issues.append("active_frame_gaps")
    return issues


def analyze_mission_vision(
    frames_path: Path,
    vision_config: Path,
    output: Path,
    *,
    capture: dict[str, Any],
) -> dict[str, Any]:
    frames = _load_frames(frames_path)
    if not frames:
        raise ValueError("Mission vision capture contains no frames")
    config = VisionTimingConfig.load(vision_config)
    config_hash = hashlib.sha256(vision_config.read_bytes()).hexdigest()
    episodes, gaps = _episodes(frames)
    events = [
        *_replay(frames, config, "fixed", recheck=False),
        *_replay(frames, config, "emma", recheck=False),
        *_replay(frames, config, "fixed", recheck=True),
        *_replay(frames, config, "emma", recheck=True),
    ]
    observations = []
    for event in events:
        if event["event"] == "observation":
            age = (
                event["at_ms"] - event["sample_at_ms"]
                if event["sample_at_ms"] is not None
                else None
            )
            observations.append(
                {
                    **event,
                    "latency_ms": event["at_ms"] - event["requested_at_ms"],
                    "sample_age_ms": age,
                }
            )
    episode_rows = _episode_rows(episodes, events)
    issues = _capture_status(frames, gaps, capture, config_hash)
    live_file = frames_path.with_name("live_events.jsonl")
    live_delays = []
    if live_file.is_file() and capture.get("source") == "xplane":
        with live_file.open(encoding="utf-8") as stream:
            for line in stream:
                event = json.loads(line)
                if event["event"] == "observation" and event["failure"] is None:
                    live_delays.append(event["received_at_ms"] - event["at_ms"])
    summary = {
        "status": "validated_capture" if not issues else "preliminary",
        "issues": issues,
        "capture": capture,
        "frame_count": len(frames),
        "frames_path": str(frames_path.resolve()),
        "frames_sha256": hashlib.sha256(frames_path.read_bytes()).hexdigest(),
        "vision_configuration_sha256": config_hash,
        "vision_configuration": config.model_dump(),
        "scan_ms": SCAN_MS,
        "rule_ms": RULE_MS,
        "deviation_kt": DEVIATION_KT,
        "coverage": dict(Counter(frame.phase.value for frame in frames if not frame.paused)),
        "live_processing_lag_ms": _stats(live_delays),
        "latency": _latency_summary([row for row in observations if row["strategy"] == "paired"]),
        "cognition": _decision_summary(episode_rows),
    }
    output.mkdir(parents=True, exist_ok=True)
    _write_csv(
        output / "visual_observations.csv",
        observations,
        (
            "strategy",
            "mode",
            "phase",
            "visit",
            "slot",
            "request_id",
            "object_id",
            "initial_fixation",
            "parent_request_id",
            "requested_at_ms",
            "at_ms",
            "received_at_ms",
            "latency_ms",
            "sample_at_ms",
            "sample_age_ms",
            "sample_sequence",
            "value",
            "failure",
        ),
    )
    _write_csv(
        output / "airspeed_episodes.csv",
        episode_rows,
        (
            "episode_id",
            "mode",
            "phase",
            "visit",
            "start_ms",
            "end_ms",
            "duration_ms",
            "duration_class",
            "censored",
            "detected",
            "detection_request_id",
            "detection_delay_ms",
            "recheck_delay_ms",
            "recheck_status",
        ),
    )
    with (output / "vision_events.jsonl").open("w", encoding="utf-8") as stream:
        for event in events:
            stream.write(json.dumps(event, allow_nan=False) + "\n")
    (output / "vision_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )
    return summary
