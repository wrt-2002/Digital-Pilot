from __future__ import annotations

from digital_pilot.assessment.workload import QueueingNetworkWorkloadEstimator
from digital_pilot.safety import Compatibility, ControlAuthorityManager, SafetySupervisor
from digital_pilot.telemetry import TelemetryEvent
from digital_pilot.types import ControlOutput, RunMode


def test_phase1_authority_is_shadow_only() -> None:
    compatibility = Compatibility(
        aircraft_ok=True,
        sop_ok=True,
        rule_set_ok=True,
        control_model_ok=True,
    )
    assert ControlAuthorityManager().authorize(RunMode.SHADOW, compatibility)
    decision = SafetySupervisor().review(
        ControlOutput(control_model_id="null", pitch=0.0, roll=0.0, yaw=0.0),
        RunMode.SHADOW,
        compatibility,
    )
    assert decision.allowed
    assert "simulator write prohibited" in decision.reasons[0]


def test_workload_reports_server_timeline_and_rule_load() -> None:
    events = [
        TelemetryEvent(run_id="r", event_type="perception.attend", module="vision"),
        TelemetryEvent(
            run_id="r",
            event_type="production.matching",
            module="production",
            payload={"duration_ms": 50},
        ),
        TelemetryEvent(run_id="r", event_type="production.selection", module="production"),
    ]
    report = QueueingNetworkWorkloadEstimator().estimate(events)
    assert report.server_utilization["production"] > report.server_utilization["vision"]
    assert report.rule_match_count == 1
    assert report.rule_selection_count == 1
    assert len(report.workload_timeline) == 3


def test_workload_sensitivity_changes_overall_score_without_changing_evidence() -> None:
    events = [
        TelemetryEvent(
            run_id="r",
            event_type="motor.transition",
            module="motor",
            payload={"state": "PREPARING", "duration_ms": 300.0},
        ),
        TelemetryEvent(
            run_id="r",
            event_type="production.execution",
            module="production",
            payload={"duration_ms": 75.0},
        ),
    ]
    low = QueueingNetworkWorkloadEstimator(0.5).estimate(events)
    high = QueueingNetworkWorkloadEstimator(1.5).estimate(events)
    assert high.overall_workload > low.overall_workload
    assert high.module_busy_time_ms == low.module_busy_time_ms
