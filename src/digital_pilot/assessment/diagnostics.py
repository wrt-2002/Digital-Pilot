from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from digital_pilot.telemetry import TelemetryEvent


class DeficitCandidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    category: str
    competency: str
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: tuple[str, ...]


class TrainingAssessment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    observed_deviation: str
    candidate_rule_deficits: tuple[DeficitCandidate, ...]
    candidate_knowledge_deficits: tuple[DeficitCandidate, ...]
    candidate_motor_deficits: tuple[DeficitCandidate, ...]
    candidate_perception_deficits: tuple[DeficitCandidate, ...]
    candidate_control_deficits: tuple[DeficitCandidate, ...]
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: tuple[str, ...]
    recommended_training_scenario: str


ObservedDeviation = str
CandidateRuleDeficit = DeficitCandidate
CandidateKnowledgeDeficit = DeficitCandidate
CandidateMotorDeficit = DeficitCandidate
CandidatePerceptionDeficit = DeficitCandidate
CandidateControlDeficit = DeficitCandidate
Confidence = float
Evidence = tuple[str, ...]
RecommendedTrainingScenario = str


class SkillDiagnosticEngine:
    def diagnose(
        self,
        deviation: str,
        competencies: tuple[str, ...],
        events: list[TelemetryEvent],
    ) -> TrainingAssessment:
        evidence_ids = tuple(event.event_id for event in events[-8:])
        competency = competencies[0] if competencies else "situation_awareness"
        perception_events = [e for e in events if e.event_type.startswith("perception")]
        motor_failures = [
            e
            for e in events
            if e.event_type == "motor.transition" and e.payload.get("state") == "FAILED"
        ]
        selected_none = [
            e
            for e in events
            if e.event_type == "production.selection" and e.payload.get("selected") is None
        ]
        perception_conf = 0.7 if not perception_events else 0.25
        rule_conf = 0.75 if selected_none else 0.25
        motor_conf = 0.8 if motor_failures else 0.2
        control_conf = 0.6 if "control" in deviation.lower() else 0.2
        knowledge_conf = 0.55 if "state" in deviation.lower() else 0.25

        def candidate(category: str, confidence: float) -> tuple[DeficitCandidate, ...]:
            return (
                DeficitCandidate(
                    category=category,
                    competency=competency,
                    confidence=confidence,
                    evidence=evidence_ids,
                ),
            )

        overall = max(perception_conf, rule_conf, motor_conf, control_conf, knowledge_conf)
        return TrainingAssessment(
            observed_deviation=deviation,
            candidate_rule_deficits=candidate("rule", rule_conf),
            candidate_knowledge_deficits=candidate("knowledge", knowledge_conf),
            candidate_motor_deficits=candidate("motor", motor_conf),
            candidate_perception_deficits=candidate("perception", perception_conf),
            candidate_control_deficits=candidate("control", control_conf),
            confidence=overall,
            evidence=evidence_ids,
            recommended_training_scenario=f"Targeted shadow scenario for {competency}",
        )
