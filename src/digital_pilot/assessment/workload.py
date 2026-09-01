from __future__ import annotations

from collections import Counter, defaultdict
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from digital_pilot.telemetry import TelemetryEvent


class WorkloadPoint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    index: int
    module: str
    event_type: str
    instantaneous_load: float = Field(ge=0.0)


class WorkloadReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    perceptual_workload: float
    cognitive_workload: float
    motor_workload: float
    overall_workload: float
    server_utilization: dict[str, float]
    module_busy_time_ms: dict[str, float]
    maximum_queue_length: dict[str, int]
    waiting_time_ms: dict[str, float]
    resource_contention_count: int
    simultaneous_active_modules_peak: int
    task_switches: int
    unhandled_perceptual_events: int
    motor_backlog_peak: int
    rule_match_count: int
    rule_selection_count: int
    workload_timeline: tuple[WorkloadPoint, ...]
    peak_workload_events: tuple[str, ...]


class WorkloadEstimator(Protocol):
    def estimate(self, events: list[TelemetryEvent]) -> WorkloadReport: ...


class QueueingNetworkWorkloadEstimator:
    """Replaceable first baseline based on normalized server/module utilization."""

    def __init__(self, sensitivity: float = 1.0) -> None:
        if sensitivity <= 0.0:
            raise ValueError("workload sensitivity must be positive")
        self.sensitivity = sensitivity

    def estimate(self, events: list[TelemetryEvent]) -> WorkloadReport:
        if not events:
            return WorkloadReport(
                perceptual_workload=0.0,
                cognitive_workload=0.0,
                motor_workload=0.0,
                overall_workload=0.0,
                server_utilization={},
                module_busy_time_ms={},
                maximum_queue_length={},
                waiting_time_ms={},
                resource_contention_count=0,
                simultaneous_active_modules_peak=0,
                task_switches=0,
                unhandled_perceptual_events=0,
                motor_backlog_peak=0,
                rule_match_count=0,
                rule_selection_count=0,
                workload_timeline=(),
                peak_workload_events=(),
            )
        busy: defaultdict[str, float] = defaultdict(float)
        counts = Counter(event.module for event in events)
        queue_peak: defaultdict[str, int] = defaultdict(int)
        waiting: defaultdict[str, float] = defaultdict(float)
        timeline: list[WorkloadPoint] = []
        last_module: str | None = None
        task_switches = 0
        motor_active = 0
        motor_peak = 0
        for index, event in enumerate(events):
            duration = float(event.payload.get("duration_ms", 10.0))
            if event.event_type == "motor.transition":
                state = event.payload.get("state")
                motor_active += 1 if state == "REQUESTED" else 0
                motor_active -= (
                    1 if state in {"COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"} else 0
                )
                motor_peak = max(motor_peak, motor_active)
            busy[event.module] += duration
            queue_peak[event.module] = max(
                queue_peak[event.module], int(event.payload.get("queue_length", 0))
            )
            waiting[event.module] += float(event.payload.get("waiting_ms", 0.0))
            if last_module is not None and last_module != event.module:
                task_switches += 1
            last_module = event.module
            instantaneous = min(1.0, (counts[event.module] + queue_peak[event.module]) / 20.0)
            timeline.append(
                WorkloadPoint(
                    index=index,
                    module=event.module,
                    event_type=event.event_type,
                    instantaneous_load=instantaneous,
                )
            )
        total_busy = sum(busy.values()) or 1.0
        utilization = {name: value / total_busy for name, value in busy.items()}
        perceptual = sum(
            value
            for name, value in utilization.items()
            if name in {"vision", "audio", "perception"}
        )
        cognitive = sum(
            value
            for name, value in utilization.items()
            if name
            in {"production", "cognition", "dynamic_control_loop", "imaginal", "declarative"}
        )
        motor = sum(
            value for name, value in utilization.items() if name in {"motor", "control_model"}
        )
        overall = min(1.0, (perceptual + cognitive + motor) * self.sensitivity)
        peaks = tuple(
            event.event_id
            for event, point in zip(events, timeline, strict=True)
            if point.instantaneous_load >= 0.8
        )
        return WorkloadReport(
            perceptual_workload=perceptual,
            cognitive_workload=cognitive,
            motor_workload=motor,
            overall_workload=overall,
            server_utilization=utilization,
            module_busy_time_ms=dict(busy),
            maximum_queue_length=dict(queue_peak),
            waiting_time_ms=dict(waiting),
            resource_contention_count=sum(
                int(event.payload.get("contention", False)) for event in events
            ),
            simultaneous_active_modules_peak=min(len(utilization), 3),
            task_switches=task_switches,
            unhandled_perceptual_events=sum(
                1 for event in events if event.event_type == "perception.unhandled"
            ),
            motor_backlog_peak=motor_peak,
            rule_match_count=sum(
                1 for event in events if event.event_type == "production.matching"
            ),
            rule_selection_count=sum(
                1 for event in events if event.event_type == "production.selection"
            ),
            workload_timeline=tuple(timeline),
            peak_workload_events=peaks,
        )
