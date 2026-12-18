"""Unit tests for routing priority and actions."""

from __future__ import annotations

import pytest

from app.config import Settings
from app.core.security import TextGuardrailResult
from app.schemas.qualification import (
    AuthorityLevel,
    BudgetBand,
    Intent,
    QualificationResult,
    ServiceType,
    TimelineBand,
)
from app.services.routing import RoutingAction, decide_routing
from app.services.scoring import LeadCategory, ScoreResult


def make_qualification(**overrides) -> QualificationResult:
    base = dict(
        service_required=ServiceType.AI_AUTOMATION,
        business_requirement="We need an AI chatbot for customer support.",
        budget="8 lakh",
        budget_band=BudgetBand.HIGH,
        timeline="within 2 weeks",
        timeline_band=TimelineBand.IMMEDIATE,
        decision_authority=AuthorityLevel.DECISION_MAKER,
        intent=Intent.NEW_PROJECT,
        confidence=0.9,
    )
    base.update(overrides)
    return QualificationResult(**base)


def make_score(category: LeadCategory, score: int | None = None) -> ScoreResult:
    return ScoreResult(
        score=score if score is not None else {"Hot": 90, "Warm": 55, "Cold": 10}[category.value],
        category=category,
        reason="test score",
        confidence=0.9,
        positive_signals=[],
        negative_signals=[],
        breakdown={},
    )


def decide(qualification=None, score=None, guardrails=None, fallback=False, settings=None):
    return decide_routing(
        qualification=qualification or make_qualification(),
        score=score or make_score(LeadCategory.HOT),
        guardrails=guardrails or TextGuardrailResult(),
        extraction_fallback_used=fallback,
        settings=settings or Settings(),
    )


class TestOptOut:
    def test_guardrail_opt_out_wins(self):
        decision = decide(guardrails=TextGuardrailResult(is_opt_out=True))
        assert decision.action == RoutingAction.OPT_OUT
        assert decision.needs_human_review is False

    def test_qualification_opt_out_flag(self):
        decision = decide(qualification=make_qualification(is_opt_out=True))
        assert decision.action == RoutingAction.OPT_OUT

    def test_opt_out_intent(self):
        decision = decide(qualification=make_qualification(intent=Intent.OPT_OUT))
        assert decision.action == RoutingAction.OPT_OUT

    def test_opt_out_beats_sensitive_and_injection(self):
        decision = decide(
            guardrails=TextGuardrailResult(
                is_opt_out=True, is_sensitive=True, sensitivity_type="legal", prompt_injection_detected=True
            )
        )
        assert decision.action == RoutingAction.OPT_OUT


class TestHumanHandover:
    def test_sensitive_handover(self):
        decision = decide(
            guardrails=TextGuardrailResult(is_sensitive=True, sensitivity_type="complaint")
        )
        assert decision.action == RoutingAction.HANDOVER_SENSITIVE
        assert decision.needs_human_review is True
        assert decision.review_reason == "sensitive_message"
        assert decision.review_priority == "high"
        assert decision.owner == "human_support_queue"

    def test_sensitive_beats_hot_and_injection(self):
        decision = decide(
            guardrails=TextGuardrailResult(
                is_sensitive=True, sensitivity_type="legal", prompt_injection_detected=True
            )
        )
        assert decision.action == RoutingAction.HANDOVER_SENSITIVE

    def test_prompt_injection_handover(self):
        decision = decide(guardrails=TextGuardrailResult(prompt_injection_detected=True))
        assert decision.action == RoutingAction.HANDOVER_SUSPICIOUS
        assert decision.needs_human_review is True
        assert decision.review_reason == "prompt_injection_suspected"
        assert decision.review_priority == "medium"
        assert decision.owner == "human_review_queue"

    def test_prompt_injection_flag_from_qualification(self):
        decision = decide(qualification=make_qualification(prompt_injection_detected=True))
        assert decision.action == RoutingAction.HANDOVER_SUSPICIOUS

    def test_injection_beats_low_confidence(self):
        decision = decide(
            qualification=make_qualification(confidence=0.2),
            guardrails=TextGuardrailResult(prompt_injection_detected=True),
        )
        assert decision.action == RoutingAction.HANDOVER_SUSPICIOUS

    def test_low_confidence_handover(self):
        decision = decide(qualification=make_qualification(confidence=0.4))
        assert decision.action == RoutingAction.HANDOVER_LOW_CONFIDENCE
        assert decision.review_reason == "low_confidence"
        assert decision.review_priority == "medium"
        assert decision.owner == "human_review_queue"

    def test_confidence_exactly_at_threshold_is_not_low(self):
        decision = decide(qualification=make_qualification(confidence=0.55))
        assert decision.action == RoutingAction.HOT_CONSULTATION

    def test_extraction_fallback_handover(self):
        decision = decide(fallback=True)
        assert decision.action == RoutingAction.HANDOVER_LOW_CONFIDENCE
        assert decision.review_reason == "extraction_fallback"

    def test_fallback_beats_hot(self):
        decision = decide(fallback=True, score=make_score(LeadCategory.HOT))
        assert decision.action == RoutingAction.HANDOVER_LOW_CONFIDENCE


class TestSalesActions:
    def test_hot_consultation(self):
        decision = decide(score=make_score(LeadCategory.HOT))
        assert decision.action == RoutingAction.HOT_CONSULTATION
        assert decision.needs_human_review is False
        assert decision.owner is None

    def test_warm_followup(self):
        decision = decide(score=make_score(LeadCategory.WARM))
        assert decision.action == RoutingAction.WARM_FOLLOWUP

    @pytest.mark.parametrize(
        "intent",
        [Intent.SPAM, Intent.JOB_OR_INTERNSHIP, Intent.PARTNERSHIP_OR_VENDOR],
    )
    def test_cold_non_sales_intent_is_parked(self, intent):
        decision = decide(
            qualification=make_qualification(intent=intent),
            score=make_score(LeadCategory.COLD),
        )
        assert decision.action == RoutingAction.COLD_PARK

    @pytest.mark.parametrize(
        "intent",
        [Intent.GENERAL_INQUIRY, Intent.UNKNOWN, Intent.NEW_PROJECT],
    )
    def test_cold_sales_intent_is_nurtured(self, intent):
        decision = decide(
            qualification=make_qualification(intent=intent),
            score=make_score(LeadCategory.COLD),
        )
        assert decision.action == RoutingAction.COLD_NURTURE


class TestThresholdsFromSettings:
    def test_custom_confidence_threshold(self):
        settings = Settings(confidence_review_threshold=0.8)
        decision = decide(
            qualification=make_qualification(confidence=0.7), settings=settings
        )
        assert decision.action == RoutingAction.HANDOVER_LOW_CONFIDENCE
