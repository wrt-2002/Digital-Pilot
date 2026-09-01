from __future__ import annotations

from digital_pilot.cognition.production import (
    ProductionModule,
    ProductionRule,
    ProductionRuleSet,
)
from digital_pilot.motor.module import (
    ContinuousActionExecutor,
    ContinuousActionPlan,
    DiscreteActionExecutor,
    DiscreteActionRequest,
    MotorModule,
    MotorState,
    MotorTimingModel,
)
from digital_pilot.telemetry import InMemoryTelemetry


def test_production_has_matching_selection_execution_trace() -> None:
    rule = ProductionRule(
        rule_id="test.rule",
        revision="1",
        status="active",
        scope="reusable",
        description="test",
        conditions={"all": [{"path": "goal.phase", "equals": "A"}]},
        actions=({"type": "update_goal", "field": "phase", "value": "B"},),
        source_reference="test",
        evidence_level="unit",
    )
    telemetry = InMemoryTelemetry()
    module = ProductionModule(
        ProductionRuleSet(rule_set_id="test", version="1", rules=(rule,), content_hash="x"),
        telemetry,
        "run",
        1,
    )
    selected, actions = module.cycle({"goal": {"phase": "A"}})
    assert selected == rule
    assert actions[0].type == "update_goal"
    assert [event.event_type for event in telemetry.events] == [
        "production.matching",
        "production.selection",
        "production.execution",
    ]


def test_discrete_and_continuous_executors_are_separate() -> None:
    telemetry = InMemoryTelemetry()
    motor = MotorModule(
        MotorTimingModel(),
        DiscreteActionExecutor(),
        ContinuousActionExecutor(),
        telemetry,
        "run",
    )
    result = motor.execute_discrete(
        DiscreteActionRequest(
            semantic_control="electrical.master",
            target_state=True,
            verification_signal="electrical.master",
            reason="test",
            source_rule_id="rule",
            sop_step_id="step",
        )
    )
    assert result["mode"] == "shadow"
    states = [event.payload["state"] for event in telemetry.events]
    assert states == [
        MotorState.REQUESTED,
        MotorState.PREPARING,
        MotorState.READY,
        MotorState.INITIATING,
        MotorState.EXECUTING,
        MotorState.VERIFYING,
        MotorState.COMPLETED,
    ]
    microsteps = motor.execute_continuous(
        ContinuousActionPlan(
            semantic_control="flight.pitch",
            start_value=0.0,
            target_value=0.3,
            duration=0.3,
            microstep_interval=0.1,
            verification_signal="attitude.pitch_deg",
        )
    )
    assert microsteps[-1] == 0.3
