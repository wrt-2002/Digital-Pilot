from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field

from digital_pilot import behavior
from digital_pilot.cognition.actions import CognitiveAction, action_from_dict
from digital_pilot.telemetry import TelemetryEvent, TelemetrySink


class DurationSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="allow")
    distribution: str = "fixed"
    value_ms: float = Field(default=50.0, ge=0.0)


class ProductionRule(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    rule_id: str
    revision: str
    status: str
    scope: str
    description: str
    conditions: dict[str, Any]
    actions: tuple[dict[str, Any], ...]
    required_buffers: tuple[str, ...] = ()
    required_resources: tuple[str, ...] = ()
    resource_locks: tuple[str, ...] = ()
    priority: int = 0
    conflict_group: str | None = None
    expected_duration: DurationSpec = DurationSpec()
    duration_distribution: dict[str, Any] = Field(default_factory=dict)
    competencies: tuple[str, ...] = ()
    strategy_tags: tuple[str, ...] = ()
    aircraft_constraints: tuple[str, ...] = ()
    task_constraints: tuple[str, ...] = ()
    source_reference: str
    evidence_level: str
    test_cases: tuple[dict[str, Any], ...] = ()
    layer: str = "core"


class RuleSetQuery(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    aircraft_id: str
    tasks: tuple[str, ...]
    strategy: str
    competency_variants: tuple[str, ...] = ()


class ProductionRuleSet(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    rule_set_id: str
    version: str
    rules: tuple[ProductionRule, ...]
    content_hash: str


class RuleValidationReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    valid: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class ProductionRuleRepository(Protocol):
    async def get_rule_set(self, query: RuleSetQuery) -> ProductionRuleSet: ...

    async def get_rule(
        self, rule_id: str, revision: str | None = None
    ) -> ProductionRule | None: ...

    async def validate(self, rule_set: ProductionRuleSet) -> RuleValidationReport: ...


class RuleConflictError(RuntimeError):
    pass


class RuleSetResolver:
    LAYERS = {
        "core": 10,
        "human": 20,
        "aircraft_family": 30,
        "avionics": 40,
        "task": 50,
        "sop_binding": 60,
        "strategy": 70,
        "competency_variant": 80,
        "pilot": 90,
    }

    def resolve(self, rules: list[ProductionRule], query: RuleSetQuery) -> ProductionRuleSet:
        eligible = [rule for rule in rules if self._eligible(rule, query)]
        groups: dict[str, list[ProductionRule]] = {}
        passthrough: list[ProductionRule] = []
        for rule in eligible:
            if rule.conflict_group:
                groups.setdefault(rule.conflict_group, []).append(rule)
            else:
                passthrough.append(rule)
        resolved = list(passthrough)
        for group, candidates in groups.items():
            ranked = sorted(candidates, key=self._rank, reverse=True)
            if len(ranked) > 1 and self._rank(ranked[0]) == self._rank(ranked[1]):
                raise RuleConflictError(
                    "Unresolvable production-rule conflict "
                    f"group={group}, rules={[r.rule_id for r in ranked[:2]]}, "
                    f"conditions={[r.conditions for r in ranked[:2]]}"
                )
            resolved.append(ranked[0])
        resolved.sort(key=lambda rule: (self.LAYERS.get(rule.layer, 0), rule.rule_id))
        material = json.dumps(
            [rule.model_dump(mode="json") for rule in resolved], sort_keys=True
        ).encode()
        digest = hashlib.sha256(material).hexdigest()
        return ProductionRuleSet(
            rule_set_id=f"resolved.{query.aircraft_id}.{query.strategy}",
            version="1.0.0",
            rules=tuple(resolved),
            content_hash=digest,
        )

    def _eligible(self, rule: ProductionRule, query: RuleSetQuery) -> bool:
        if rule.status != "active":
            return False
        if rule.aircraft_constraints and query.aircraft_id not in rule.aircraft_constraints:
            return False
        if rule.task_constraints and not set(rule.task_constraints).intersection(query.tasks):
            return False
        if rule.strategy_tags and query.strategy not in rule.strategy_tags:
            return False
        if rule.layer == "competency_variant" and rule.scope not in query.competency_variants:
            return False
        return True

    def _rank(self, rule: ProductionRule) -> tuple[int, int, str]:
        specificity = len(rule.aircraft_constraints) + len(rule.task_constraints)
        return (rule.priority, specificity + self.LAYERS.get(rule.layer, 0), rule.revision)


class YamlProductionRuleRepository:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._rules: list[ProductionRule] | None = None
        self.resolver = RuleSetResolver()

    def _load(self) -> list[ProductionRule]:
        if self._rules is None:
            loaded: list[ProductionRule] = []
            for path in sorted(self.root.rglob("*.yaml")):
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                records = raw.get("rules", [raw])
                loaded.extend(ProductionRule.model_validate(item) for item in records if item)
            self._rules = loaded
        return list(self._rules)

    async def get_rule_set(self, query: RuleSetQuery) -> ProductionRuleSet:
        return self.resolver.resolve(self._load(), query)

    async def get_rule(self, rule_id: str, revision: str | None = None) -> ProductionRule | None:
        candidates = [rule for rule in self._load() if rule.rule_id == rule_id]
        if revision is not None:
            return next((rule for rule in candidates if rule.revision == revision), None)
        return (
            sorted(candidates, key=lambda rule: rule.revision, reverse=True)[0]
            if candidates
            else None
        )

    async def validate(self, rule_set: ProductionRuleSet) -> RuleValidationReport:
        errors: list[str] = []
        ids: set[tuple[str, str]] = set()
        for rule in rule_set.rules:
            key = (rule.rule_id, rule.revision)
            if key in ids:
                errors.append(f"duplicate rule revision: {key}")
            ids.add(key)
            if not rule.actions:
                errors.append(f"rule has no actions: {rule.rule_id}")
            if any("dataref" in json.dumps(action).lower() for action in rule.actions):
                errors.append(f"rule contains forbidden DataRef coupling: {rule.rule_id}")
        return RuleValidationReport(valid=not errors, errors=tuple(errors))


@dataclass
class GoalBuffer:
    values: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImaginalBuffer:
    values: dict[str, Any] = field(default_factory=dict)


@dataclass
class DeclarativeBuffer:
    values: dict[str, Any] = field(default_factory=dict)


class IntentionalModule:
    def __init__(self, goal_buffer: GoalBuffer | None = None) -> None:
        self.buffer = goal_buffer or GoalBuffer()


class ImaginalModule:
    def __init__(self, buffer: ImaginalBuffer | None = None) -> None:
        self.buffer = buffer or ImaginalBuffer()


class DeclarativeMemory:
    def __init__(self) -> None:
        self.chunks: dict[str, dict[str, Any]] = {}
        self.buffer = DeclarativeBuffer()


class TaskMemory(DeclarativeMemory):
    pass


class StrategyManager:
    def __init__(self, strategy: str) -> None:
        self.strategy = strategy


class CompetencyModel:
    def __init__(self, ratings: dict[str, float]) -> None:
        self.ratings = ratings


class ProductionMatcher:
    def match(
        self, rules: tuple[ProductionRule, ...], context: dict[str, Any]
    ) -> list[ProductionRule]:
        return [rule for rule in rules if self._matches(rule.conditions, context)]

    def _matches(self, conditions: dict[str, Any], context: dict[str, Any]) -> bool:
        tests = conditions.get("all", [])
        for test in tests:
            path = test.get("path")
            if not path:
                continue
            value: Any = context
            for part in str(path).split("."):
                if not isinstance(value, dict) or part not in value:
                    return False
                value = value[part]
            if "equals" in test and value != test["equals"]:
                return False
            if "gte" in test and not value >= test["gte"]:
                return False
            if "lte" in test and not value <= test["lte"]:
                return False
        return True


class ProductionSelector:
    def __init__(self, random_seed: int) -> None:
        self.random = random.Random(random_seed)

    def select(self, candidates: list[ProductionRule]) -> ProductionRule | None:
        if not candidates:
            return None
        highest = max(rule.priority for rule in candidates)
        finalists = sorted(
            (rule for rule in candidates if rule.priority == highest),
            key=lambda rule: rule.rule_id,
        )
        return self.random.choice(finalists)


class ProductionExecutor:
    def execute(self, rule: ProductionRule) -> tuple[CognitiveAction, ...]:
        return tuple(action_from_dict(dict(action)) for action in rule.actions)


class ProductionModule:
    """Strict Matching -> Selection -> Execution production cycle."""

    def __init__(
        self,
        rule_set: ProductionRuleSet,
        telemetry: TelemetrySink,
        run_id: str,
        random_seed: int,
        execution_time_s: float | None = None,
        stochastic_variation: float = 0.0,
    ) -> None:
        self.rule_set = rule_set
        self.telemetry = telemetry
        self.run_id = run_id
        self.matcher = ProductionMatcher()
        self.selector = ProductionSelector(random_seed)
        self.executor = ProductionExecutor()
        self.execution_time_s = execution_time_s
        self.stochastic_variation = stochastic_variation
        self.duration_random = random.Random(random_seed ^ 0x51A7)

    def _duration_ms(self, selected: ProductionRule | None) -> float:
        if selected is None:
            return 0.0
        baseline = (
            self.execution_time_s * 1000.0
            if self.execution_time_s is not None
            else selected.expected_duration.value_ms
        )
        if self.stochastic_variation <= 0.0:
            return baseline
        multiplier = self.duration_random.uniform(
            1.0 - self.stochastic_variation,
            1.0 + self.stochastic_variation,
        )
        return max(0.0, baseline * multiplier)

    def cycle(
        self, context: dict[str, Any]
    ) -> tuple[ProductionRule | None, tuple[CognitiveAction, ...]]:
        candidates = self.matcher.match(self.rule_set.rules, context)
        match_event = TelemetryEvent(
            run_id=self.run_id,
            event_type="production.matching",
            module="production",
            payload={"candidates": [rule.rule_id for rule in candidates]},
        )
        self.telemetry.emit(match_event)
        selected = self.selector.select(candidates)
        select_event = TelemetryEvent(
            run_id=self.run_id,
            event_type="production.selection",
            module="production",
            payload={"selected": selected.rule_id if selected else None},
            causes=(match_event.event_id,),
        )
        self.telemetry.emit(select_event)
        with behavior.span(
            "cognition", "production.rule_execution", source="shadow_production",
            rule_id=selected.rule_id if selected else None,
            candidates=match_event.payload["candidates"],
        ) as rule_event:
            actions = self.executor.execute(selected) if selected else ()
            behavior.annotation(
                decision=actions, status_detail="selected" if selected else "no_match"
            )
        action_records = [action.model_dump(mode="json") for action in actions]
        duration_ms = self._duration_ms(selected)
        behavior.point(
            "cognition", "production.result", source="shadow_production",
            rule_id=selected.rule_id if selected else None, decision=action_records,
            nominal_duration_ms=duration_ms, status_detail="selected" if selected else "no_match",
            rule_event_id=rule_event.identifier if rule_event else None,
        )
        self.telemetry.emit(
            TelemetryEvent(
                run_id=self.run_id,
                event_type="production.execution",
                module="production",
                payload={
                    "rule_id": selected.rule_id if selected else None,
                    "actions": action_records,
                    "duration_ms": duration_ms,
                },
                causes=(select_event.event_id,),
            )
        )
        return selected, actions


class CognitiveSubnetwork:
    def __init__(
        self,
        intentional: IntentionalModule,
        imaginal: ImaginalModule,
        declarative: DeclarativeMemory,
        production: ProductionModule,
        task_memory: TaskMemory,
        strategy: StrategyManager,
        competency: CompetencyModel,
    ) -> None:
        self.intentional = intentional
        self.imaginal = imaginal
        self.declarative = declarative
        self.production = production
        self.task_memory = task_memory
        self.strategy = strategy
        self.competency = competency
