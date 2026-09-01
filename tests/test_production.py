from __future__ import annotations

from pathlib import Path

import pytest

from digital_pilot.cognition.production import (
    ProductionRule,
    RuleConflictError,
    RuleSetQuery,
    RuleSetResolver,
    YamlProductionRuleRepository,
)


@pytest.mark.asyncio
async def test_repository_resolves_and_validates_versioned_rules() -> None:
    repo = YamlProductionRuleRepository(Path("configs/production_rules"))
    query = RuleSetQuery(
        aircraft_id="xplane11.laminar.c172sp.steam",
        tasks=("preflight", "takeoff"),
        strategy="outside_first",
    )
    rule_set = await repo.get_rule_set(query)
    assert len(rule_set.rules) == 8
    assert len(rule_set.content_hash) == 64
    assert (await repo.validate(rule_set)).valid


def _rule(rule_id: str) -> ProductionRule:
    return ProductionRule(
        rule_id=rule_id,
        revision="1.0.0",
        status="active",
        scope="reusable",
        description="test",
        conditions={"all": [{"path": "goal.phase", "equals": "X"}]},
        actions=({"type": "update_goal", "field": "phase", "value": "Y"},),
        priority=10,
        conflict_group="same",
        source_reference="test",
        evidence_level="unit_test",
        layer="core",
    )


def test_unresolvable_conflict_stops_model() -> None:
    query = RuleSetQuery(
        aircraft_id="aircraft",
        tasks=("task",),
        strategy="standard",
    )
    with pytest.raises(RuleConflictError) as error:
        RuleSetResolver().resolve([_rule("a"), _rule("b")], query)
    assert "a" in str(error.value) and "b" in str(error.value)
