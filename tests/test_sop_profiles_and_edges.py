from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from digital_pilot.assessment.diagnostics import SkillDiagnosticEngine
from digital_pilot.cognition.production import (
    CognitiveSubnetwork,
    CompetencyModel,
    DeclarativeMemory,
    ImaginalModule,
    IntentionalModule,
    ProductionMatcher,
    ProductionModule,
    ProductionRule,
    ProductionRuleSet,
    ProductionSelector,
    RuleSetQuery,
    RuleSetResolver,
    StrategyManager,
    TaskMemory,
    YamlProductionRuleRepository,
)
from digital_pilot.mission.sop import (
    Mission,
    MissionEngine,
    SopAction,
    SopEngine,
    SopPackage,
    SopStep,
)
from digital_pilot.registry.repositories import DatasetRepository, PilotProfileRepository
from digital_pilot.telemetry import InMemoryTelemetry, TelemetryEvent


def _rule(**updates: object) -> ProductionRule:
    values: dict[str, object] = {
        "rule_id": "edge",
        "revision": "1",
        "status": "active",
        "scope": "reusable",
        "description": "edge",
        "conditions": {"all": []},
        "actions": ({"type": "update_goal", "field": "phase", "value": "B"},),
        "source_reference": "test",
        "evidence_level": "unit",
    }
    values.update(updates)
    return ProductionRule.model_validate(values)


def test_fourteen_sop_items_traverse_seven_phase_template() -> None:
    package = SopPackage.load(Path("configs/sops/c172sp.steam.phase1_preflight/1.0.0.yaml"))
    assert len(package.steps) == 14
    assert len(SopEngine.phases) == 7
    engine = SopEngine(package)
    visited: list[tuple[str, str]] = []
    while not engine.complete:
        visited.append((engine.current_step.step_id, engine.current_phase.value))
        engine.advance_phase()
    assert len(visited) == 98
    prime = next(step for step in package.steps if step.step_id.endswith("prime_mixture"))
    assert [action.target_state for action in prime.action_sequence] == [1.0, 0.0]
    assert prime.action_sequence[0].hold_seconds == 5.0


def test_sop_action_contract_and_mission_edges() -> None:
    legacy = SopStep(
        step_id="s",
        checklist_text="x",
        target_component="x",
        expected_state=True,
        semantic_action={"semantic_control": "x", "target_state": True},
        verification="x",
        timeout=1.0,
        failure_action="stop",
        competencies=(),
    )
    assert legacy.action_sequence == (SopAction(semantic_control="x", target_state=True),)
    no_action = legacy.model_copy(update={"semantic_action": None})
    assert no_action.action_sequence == ()
    with pytest.raises(ValueError, match="not both"):
        SopStep.model_validate(
            {
                **legacy.model_dump(),
                "actions": [{"semantic_control": "x", "target_state": True}],
            }
        )

    mission = Mission(
        mission_id="m",
        version="1",
        phases=("a", "b"),
        enabled_phase1_phases=("a", "b"),
    )
    mission_engine = MissionEngine(mission)
    assert mission_engine.current_phase == "a"
    assert mission_engine.advance() == "b"
    assert mission_engine.advance() is None


def test_profiles_dataset_and_production_edges() -> None:
    profiles = PilotProfileRepository()
    standard = profiles.load(Path("configs/pilot_profiles/reference_standard_pilot/1.0.0.yaml"))
    slow = profiles.load(Path("configs/pilot_profiles/slow_visual_scan_pilot/1.0.0.yaml"))
    assert slow.visual_encoding_speed < standard.visual_encoding_speed
    assert slow.workload_sensitivity > standard.workload_sensitivity
    dataset = DatasetRepository().load(Path("configs/datasets/xu_2024_reference/1.0.0.yaml"))
    assert all("sample_size" in record for record in dataset.records)

    query = RuleSetQuery(aircraft_id="a", tasks=("task",), strategy="standard")
    rules = [
        _rule(status="inactive"),
        _rule(rule_id="aircraft", aircraft_constraints=("other",)),
        _rule(rule_id="task", task_constraints=("other",)),
        _rule(rule_id="strategy", strategy_tags=("other",)),
        _rule(rule_id="variant", layer="competency_variant", scope="missing"),
        _rule(rule_id="eligible"),
    ]
    resolved = RuleSetResolver().resolve(rules, query)
    assert [rule.rule_id for rule in resolved.rules] == ["eligible"]
    assert ProductionSelector(1).select([]) is None
    matcher = ProductionMatcher()
    bounded = _rule(conditions={"all": [{"path": "x", "gte": 2, "lte": 3}]})
    assert matcher.match((bounded,), {"x": 2})
    assert not matcher.match((_rule(conditions={"all": [{"path": "missing", "equals": 1}]}),), {})


@pytest.mark.asyncio
async def test_rule_repository_lookup_validation_and_cognitive_composition() -> None:
    repository = YamlProductionRuleRepository(Path("configs/production_rules"))
    assert await repository.get_rule("core.preflight.attend_checklist", "1.0.0")
    assert await repository.get_rule("missing") is None
    invalid = ProductionRuleSet(
        rule_set_id="bad",
        version="1",
        content_hash="x",
        rules=(
            _rule(rule_id="duplicate", actions=()),
            _rule(rule_id="duplicate", actions=({"type": "x", "dataref": "sim/x"},)),
        ),
    )
    validation = await repository.validate(invalid)
    assert not validation.valid
    assert len(validation.errors) == 3

    telemetry = InMemoryTelemetry()
    module = ProductionModule(
        ProductionRuleSet(rule_set_id="r", version="1", rules=(_rule(),), content_hash="x"),
        telemetry,
        "run",
        1,
    )
    network = CognitiveSubnetwork(
        IntentionalModule(),
        ImaginalModule(),
        DeclarativeMemory(),
        module,
        TaskMemory(),
        StrategyManager("standard"),
        CompetencyModel({"skill": 1.0}),
    )
    assert network.production is module


def test_diagnostic_failure_scenario_matrix_is_evidence_linked() -> None:
    path = Path("configs/diagnostics/failure_scenarios/1.0.0.yaml")
    matrix = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert matrix["schema_version"] == "1.0"
    assert len(matrix["scenarios"]) == 7
    for scenario in matrix["scenarios"]:
        signal = scenario["signal"]
        event = TelemetryEvent(
            run_id="fixture",
            event_type=(
                "production.selection"
                if signal == "production_none"
                else "motor.transition"
                if signal == "motor_failed"
                else "diagnostic.observation"
            ),
            module="fixture",
            payload={
                "selected": None,
                "state": "FAILED" if signal == "motor_failed" else None,
            },
        )
        result = SkillDiagnosticEngine().diagnose(
            scenario["deviation"], ("procedural_sequence",), [event]
        )
        candidates = getattr(result, f"candidate_{scenario['expected_category']}_deficits")
        assert candidates[0].evidence == (event.event_id,)
        assert candidates[0].confidence >= 0.55
