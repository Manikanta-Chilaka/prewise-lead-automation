"""Unit tests for the deterministic lead scoring rubric."""

from __future__ import annotations

from app.core.security import TextGuardrailResult
from app.schemas.qualification import (
    AuthorityLevel,
    BudgetBand,
    Intent,
    QualificationResult,
    ServiceType,
    TimelineBand,
)
from app.services.scoring import (
    LeadCategory,
    ScoringConfig,
    ScoringWeights,
    score_lead,
)

HOT_MESSAGE = (
    "Hi, I need an AI chatbot for our website and WhatsApp. "
    "Budget is 8 lakh. Please call me on 9811122233."
)


def make_qualification(**overrides) -> QualificationResult:
    base = dict(
        customer_name="Rahul Sharma",
        email="rahul@example.com",
        business_requirement=(
            "We need an AI customer support chatbot integrated with our website and WhatsApp."
        ),
        service_required=ServiceType.AI_AUTOMATION,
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


class TestFullScore:
    def test_ideal_lead_scores_100_hot(self):
        result = score_lead(make_qualification(), HOT_MESSAGE)
        assert result.score == 100
        assert result.category == LeadCategory.HOT
        assert result.breakdown == {
            "budget_fit": 25,
            "requirement_clarity": 20,
            "timeline_urgency": 20,
            "decision_authority": 15,
            "business_relevance": 10,
            "customer_intent": 10,
        }
        assert "Hot lead (score 100/100" in result.reason
        assert "budget_fit 25/25" in result.reason
        assert "Prompt-injection" not in result.reason
        assert result.positive_signals
        assert result.negative_signals == []

    def test_weights_total_100(self):
        assert ScoringWeights().total() == 100


class TestDimensionPoints:
    def test_budget_bands(self):
        for band, points in (
            (BudgetBand.HIGH, 25),
            (BudgetBand.MEDIUM, 18),
            (BudgetBand.LOW, 8),
            (BudgetBand.UNKNOWN, 0),
        ):
            result = score_lead(make_qualification(budget="quoted", budget_band=band), HOT_MESSAGE)
            assert result.breakdown["budget_fit"] == points

    def test_timeline_bands(self):
        for band, points in (
            (TimelineBand.IMMEDIATE, 20),
            (TimelineBand.SHORT, 12),
            (TimelineBand.LONG, 5),
            (TimelineBand.UNKNOWN, 0),
        ):
            result = score_lead(make_qualification(timeline="quoted", timeline_band=band), HOT_MESSAGE)
            assert result.breakdown["timeline_urgency"] == points

    def test_decision_authority_points(self):
        for level, points in (
            (AuthorityLevel.DECISION_MAKER, 15),
            (AuthorityLevel.INFLUENCER, 7),
            (AuthorityLevel.UNKNOWN, 0),
        ):
            result = score_lead(make_qualification(decision_authority=level), HOT_MESSAGE)
            assert result.breakdown["decision_authority"] == points

    def test_requirement_clarity_short_medium_long(self):
        short = score_lead(
            make_qualification(business_requirement="Need a website."), HOT_MESSAGE
        )
        medium = score_lead(
            make_qualification(business_requirement="Need a website for my bakery in Pune."),
            HOT_MESSAGE,
        )
        long = score_lead(
            make_qualification(
                business_requirement=(
                    "We need a website for our bakery with online ordering, a gallery "
                    "and a contact form for customers."
                )
            ),
            HOT_MESSAGE,
        )
        assert short.breakdown["requirement_clarity"] == 13  # 6 present + 7 service
        assert medium.breakdown["requirement_clarity"] == 17  # 6 + 4 + 7
        assert long.breakdown["requirement_clarity"] == 20  # 6 + 7 + 7

    def test_requirement_clarity_without_requirement(self):
        result = score_lead(
            make_qualification(business_requirement=None), HOT_MESSAGE
        )
        assert result.breakdown["requirement_clarity"] == 7
        assert "No business requirement stated" in result.negative_signals

    def test_requirement_clarity_unknown_service(self):
        result = score_lead(
            make_qualification(service_required=ServiceType.UNKNOWN), HOT_MESSAGE
        )
        assert result.breakdown["requirement_clarity"] == 13  # 6 + 7, no service points
        assert "Service required is unclear" in result.negative_signals

    def test_business_relevance_by_intent(self):
        cases = [
            (Intent.NEW_PROJECT, ServiceType.WEB_DEVELOPMENT, 10),
            (Intent.NEW_PROJECT, ServiceType.UNKNOWN, 6),
            (Intent.GENERAL_INQUIRY, ServiceType.WEB_DEVELOPMENT, 5),
            (Intent.UNKNOWN, ServiceType.UNKNOWN, 2),
            (Intent.SUPPORT_OR_COMPLAINT, ServiceType.WEB_DEVELOPMENT, 0),
        ]
        for intent, service, points in cases:
            result = score_lead(
                make_qualification(intent=intent, service_required=service), HOT_MESSAGE
            )
            assert result.breakdown["business_relevance"] == points

    def test_customer_intent_components(self):
        full = score_lead(make_qualification(), HOT_MESSAGE)
        assert full.breakdown["customer_intent"] == 10

        next_step_only = score_lead(
            make_qualification(email=None, phone=None),
            "Please share your quote.",
        )
        assert next_step_only.breakdown["customer_intent"] == 3

        buying_only = score_lead(
            make_qualification(email=None, phone=None),
            "I want a website.",
        )
        assert buying_only.breakdown["customer_intent"] == 4

        contact_only = score_lead(make_qualification(), "Budget is 8 lakh.")
        assert contact_only.breakdown["customer_intent"] == 3

        none = score_lead(
            make_qualification(email=None, phone=None), "Budget is 8 lakh."
        )
        assert none.breakdown["customer_intent"] == 0


class TestThresholds:
    def test_score_70_is_hot(self):
        qualification = make_qualification(
            email=None,
            phone=None,
            business_requirement=(
                "We need a custom analytics dashboard for our sales team with monthly reports."
            ),
            service_required=ServiceType.DATA_ANALYTICS,
            budget="8 lakh",
            budget_band=BudgetBand.HIGH,
            timeline=None,
            timeline_band=TimelineBand.UNKNOWN,
            decision_authority=AuthorityLevel.DECISION_MAKER,
            intent=Intent.NEW_PROJECT,
        )
        result = score_lead(qualification, "Budget is 8 lakh.")
        assert result.score == 70
        assert result.category == LeadCategory.HOT

    def test_score_40_is_warm(self):
        qualification = make_qualification(
            email="lead@example.com",
            phone=None,
            business_requirement="Need a website.",
            service_required=ServiceType.WEB_DEVELOPMENT,
            budget="low budget",
            budget_band=BudgetBand.LOW,
            timeline=None,
            timeline_band=TimelineBand.UNKNOWN,
            decision_authority=AuthorityLevel.INFLUENCER,
            intent=Intent.GENERAL_INQUIRY,
        )
        result = score_lead(qualification, "I want a website.")
        assert result.score == 40
        assert result.category == LeadCategory.WARM

    def test_score_39_is_cold(self):
        qualification = make_qualification(
            email="lead@example.com",
            phone=None,
            business_requirement="Need a website.",
            service_required=ServiceType.WEB_DEVELOPMENT,
            budget="low budget",
            budget_band=BudgetBand.LOW,
            timeline=None,
            timeline_band=TimelineBand.UNKNOWN,
            decision_authority=AuthorityLevel.INFLUENCER,
            intent=Intent.GENERAL_INQUIRY,
        )
        result = score_lead(qualification, "Please share your quote.")
        assert result.score == 39
        assert result.category == LeadCategory.COLD

    def test_custom_thresholds(self):
        config = ScoringConfig(hot_threshold=50, warm_threshold=30)
        result = score_lead(make_qualification(), HOT_MESSAGE, config=config)
        assert result.score == 100
        assert result.category == LeadCategory.HOT
        assert "hot threshold 50" in result.reason


class TestSafetyOverrides:
    def test_sensitive_lead_is_capped_to_cold(self):
        result = score_lead(
            make_qualification(is_sensitive=True, sensitivity_type="complaint"), HOT_MESSAGE
        )
        assert result.score <= 15
        assert result.category == LeadCategory.COLD
        assert result.breakdown["business_relevance"] == 0
        assert result.breakdown["customer_intent"] == 0
        assert any("Sensitive message" in signal for signal in result.negative_signals)
        assert "capped at Cold" in result.reason

    def test_guardrail_sensitive_flag_also_caps(self):
        guardrails = TextGuardrailResult(is_sensitive=True, sensitivity_type="legal")
        result = score_lead(make_qualification(), HOT_MESSAGE, guardrails=guardrails)
        assert result.score <= 15
        assert result.category == LeadCategory.COLD

    def test_spam_forced_cold(self):
        result = score_lead(make_qualification(intent=Intent.SPAM, is_spam=True), HOT_MESSAGE)
        assert result.score <= 15
        assert result.category == LeadCategory.COLD
        assert any("Non-sales intent" in signal for signal in result.negative_signals)

    def test_job_and_vendor_forced_cold(self):
        for intent in (Intent.JOB_OR_INTERNSHIP, Intent.PARTNERSHIP_OR_VENDOR):
            result = score_lead(make_qualification(intent=intent), HOT_MESSAGE)
            assert result.category == LeadCategory.COLD
            assert result.score <= 15

    def test_prompt_injection_caps_below_hot(self):
        result = score_lead(
            make_qualification(prompt_injection_detected=True), HOT_MESSAGE
        )
        assert result.score == 69
        assert result.category == LeadCategory.WARM
        assert any("Prompt-injection" in signal for signal in result.negative_signals)
        assert "capped below the Hot threshold" in result.reason

    def test_injection_cap_uses_configured_hot_threshold(self):
        config = ScoringConfig(hot_threshold=60, warm_threshold=30)
        result = score_lead(
            make_qualification(prompt_injection_detected=True), HOT_MESSAGE, config=config
        )
        assert result.score == 59
        assert result.category == LeadCategory.WARM

    def test_injection_does_not_raise_low_scores(self):
        qualification = make_qualification(
            prompt_injection_detected=True,
            business_requirement="Need a website.",
            service_required=ServiceType.WEB_DEVELOPMENT,
            budget="low budget",
            budget_band=BudgetBand.LOW,
            timeline=None,
            timeline_band=TimelineBand.UNKNOWN,
            decision_authority=AuthorityLevel.UNKNOWN,
            email=None,
            phone=None,
            intent=Intent.GENERAL_INQUIRY,
        )
        result = score_lead(qualification, "Budget is low.")
        assert result.score < 69
        assert result.category == LeadCategory.COLD
