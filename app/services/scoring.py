"""Deterministic, explainable lead scoring.

The LLM extracts structured facts; this module turns those facts into a
0-100 score and a Hot / Warm / Cold category using fixed rules. The LLM never
sets the score or category itself, and customers cannot influence it with
text instructions.

Six weighted dimensions (defaults, total 100):
    budget_fit            25
    requirement_clarity   20
    timeline_urgency      20
    decision_authority    15
    business_relevance    10
    customer_intent       10

Thresholds (configurable via environment variables):
    Hot  >= 70
    Warm >= 40
    Cold <  40

Conservative rules:
* Missing information earns zero points for that dimension.
* Spam, job/internship and vendor/partnership requests are forced Cold.
* Sensitive messages are capped to Cold and handed over to a human.
* Prompt-injection attempts cap the score below the Hot threshold and are
  handed over to a human.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from app.core.security import TextGuardrailResult
from app.schemas.qualification import (
    AuthorityLevel,
    BudgetBand,
    Intent,
    QualificationResult,
    ServiceType,
    TimelineBand,
)


class LeadCategory(str, Enum):
    HOT = "Hot"
    WARM = "Warm"
    COLD = "Cold"


@dataclass(frozen=True)
class ScoringWeights:
    """Maximum points per dimension. Change these to re-tune the rubric."""

    budget_fit: int = 25
    requirement_clarity: int = 20
    timeline_urgency: int = 20
    decision_authority: int = 15
    business_relevance: int = 10
    customer_intent: int = 10

    def total(self) -> int:
        return (
            self.budget_fit
            + self.requirement_clarity
            + self.timeline_urgency
            + self.decision_authority
            + self.business_relevance
            + self.customer_intent
        )


@dataclass(frozen=True)
class ScoringConfig:
    weights: ScoringWeights = field(default_factory=ScoringWeights)
    hot_threshold: int = 70
    warm_threshold: int = 40


@dataclass
class ScoreResult:
    score: int
    category: LeadCategory
    reason: str
    confidence: float
    positive_signals: list[str]
    negative_signals: list[str]
    breakdown: dict[str, int]


NON_SALES_INTENTS = {
    Intent.SPAM,
    Intent.JOB_OR_INTERNSHIP,
    Intent.PARTNERSHIP_OR_VENDOR,
    Intent.OPT_OUT,
}

_BUYING_VERB_RE = re.compile(
    r"\b(?:need|want|require|looking for|planning to|plan to|interested in|hire|start|begin|kick[- ]?off|"
    r"chahiye|chaiye|banwa\w*|banani|karwana|venum|venam|kavali|beku|pahije)\b",
    re.IGNORECASE,
)
_NEXT_STEP_RE = re.compile(
    r"\b(?:quote|quotation|proposal|estimate|costing|pricing details|call me|schedule|meeting|demo|discuss|"
    r"consultation|send (?:me )?details|share (?:your )?(?:portfolio|details|proposal)|callback|call back)\b",
    re.IGNORECASE,
)

SERVICE_LABELS: dict[ServiceType, str] = {
    ServiceType.WEB_DEVELOPMENT: "website development",
    ServiceType.MOBILE_APP: "mobile app development",
    ServiceType.AI_AUTOMATION: "AI automation",
    ServiceType.CLOUD_DEVOPS: "cloud/DevOps",
    ServiceType.DATA_ANALYTICS: "data analytics",
    ServiceType.UI_UX: "UI/UX design",
    ServiceType.DIGITAL_MARKETING: "digital marketing",
    ServiceType.CYBERSECURITY: "cybersecurity",
    ServiceType.OTHER: "other services",
    ServiceType.UNKNOWN: "an unspecified service",
}


def _score_budget_fit(result: QualificationResult, weights: ScoringWeights) -> tuple[int, list[str], list[str]]:
    max_points = weights.budget_fit
    band = result.budget_band
    if band == BudgetBand.HIGH:
        return max_points, [f"Budget fits well ({result.budget or 'high budget'})"], []
    if band == BudgetBand.MEDIUM:
        return round(max_points * 0.72), [f"Reasonable budget ({result.budget or 'medium budget'})"], []
    if band == BudgetBand.LOW:
        return round(max_points * 0.32), [], [f"Low budget ({result.budget or 'below INR 1.5 lakh'})"]
    return 0, [], ["No budget stated"]


def _score_requirement_clarity(result: QualificationResult, weights: ScoringWeights) -> tuple[int, list[str], list[str]]:
    max_points = weights.requirement_clarity
    present_points = round(max_points * 0.30)
    detail_full_points = round(max_points * 0.35)
    service_points = max_points - present_points - detail_full_points

    points = 0
    positives: list[str] = []
    negatives: list[str] = []

    requirement = (result.business_requirement or "").strip()
    word_count = len(requirement.split())
    if requirement:
        points += present_points
        if word_count >= 12:
            points += detail_full_points
            positives.append("Requirement described in detail")
        elif word_count >= 7:
            points += round(detail_full_points * 0.55)
            positives.append("Requirement described briefly")
        else:
            positives.append("Requirement mentioned but very short")
    else:
        negatives.append("No business requirement stated")

    if result.service_required == ServiceType.UNKNOWN:
        negatives.append("Service required is unclear")
    elif result.service_required == ServiceType.OTHER:
        points += round(service_points * 0.5)
        positives.append("Service need identified (other)")
    else:
        points += service_points
        positives.append(f"Clear service need ({SERVICE_LABELS[result.service_required]})")

    return points, positives, negatives


def _score_timeline_urgency(result: QualificationResult, weights: ScoringWeights) -> tuple[int, list[str], list[str]]:
    max_points = weights.timeline_urgency
    band = result.timeline_band
    if band == TimelineBand.IMMEDIATE:
        return max_points, [f"Urgent timeline ({result.timeline or 'within 2 weeks'})"], []
    if band == TimelineBand.SHORT:
        return round(max_points * 0.6), [f"Near-term timeline ({result.timeline or 'within 2 months'})"], []
    if band == TimelineBand.LONG:
        return round(max_points * 0.25), [], [f"Long timeline ({result.timeline or 'more than 2 months'})"]
    return 0, [], ["No timeline stated"]


def _score_decision_authority(result: QualificationResult, weights: ScoringWeights) -> tuple[int, list[str], list[str]]:
    max_points = weights.decision_authority
    level = result.decision_authority
    if level == AuthorityLevel.DECISION_MAKER:
        return max_points, ["Sender is the decision maker"], []
    if level == AuthorityLevel.INFLUENCER:
        return round(max_points * 0.45), [], ["Sender is an influencer; approval needed from someone else"]
    return 0, [], ["Decision-making authority unknown"]


def _score_business_relevance(result: QualificationResult, weights: ScoringWeights) -> tuple[int, list[str], list[str]]:
    max_points = weights.business_relevance
    intent = result.intent
    service_known = result.service_required not in {ServiceType.UNKNOWN}

    if intent == Intent.NEW_PROJECT:
        if service_known:
            return max_points, ["Genuine new-project enquiry for a service we offer"], []
        return round(max_points * 0.6), ["Genuine new-project enquiry"], ["Service required is unclear"]
    if intent == Intent.GENERAL_INQUIRY:
        return round(max_points * 0.5), ["General enquiry about services"], []
    if intent == Intent.UNKNOWN:
        return round(max_points * 0.2), [], ["Intent is unclear"]
    if intent == Intent.SUPPORT_OR_COMPLAINT:
        return 0, [], ["Support/complaint message rather than a sales enquiry"]
    return 0, [], [f"Non-sales intent ({intent.value})"]


def _score_customer_intent(
    result: QualificationResult, original_message: str, weights: ScoringWeights
) -> tuple[int, list[str], list[str]]:
    max_points = weights.customer_intent
    buying_points = round(max_points * 0.4)
    next_step_points = round(max_points * 0.3)
    contact_points = max_points - buying_points - next_step_points

    points = 0
    positives: list[str] = []
    negatives: list[str] = []

    if _BUYING_VERB_RE.search(original_message):
        points += buying_points
        positives.append("Expresses a clear need or buying intent")
    if _NEXT_STEP_RE.search(original_message):
        points += next_step_points
        positives.append("Asked for a concrete next step (quote/call/meeting)")
    if result.email or result.phone:
        points += contact_points
        positives.append("Shared contact details")

    points = min(points, max_points)
    if not _BUYING_VERB_RE.search(original_message) and not _NEXT_STEP_RE.search(original_message):
        negatives.append("No explicit next step requested")
    return points, positives, negatives


def score_lead(
    qualification: QualificationResult,
    original_message: str,
    *,
    guardrails: TextGuardrailResult | None = None,
    config: ScoringConfig | None = None,
) -> ScoreResult:
    """Score a qualified lead deterministically and return a full explanation."""
    config = config or ScoringConfig()
    weights = config.weights

    breakdown: dict[str, int] = {}
    positives: list[str] = []
    negatives: list[str] = []

    dimension_scorers = [
        ("budget_fit", _score_budget_fit(qualification, weights)),
        ("requirement_clarity", _score_requirement_clarity(qualification, weights)),
        ("timeline_urgency", _score_timeline_urgency(qualification, weights)),
        ("decision_authority", _score_decision_authority(qualification, weights)),
        ("business_relevance", _score_business_relevance(qualification, weights)),
        ("customer_intent", _score_customer_intent(qualification, original_message, weights)),
    ]
    for name, (points, dim_positives, dim_negatives) in dimension_scorers:
        breakdown[name] = points
        positives.extend(dim_positives)
        negatives.extend(dim_negatives)

    raw_score = sum(breakdown.values())
    score = max(0, min(100, raw_score))
    notes: list[str] = []

    is_sensitive = qualification.is_sensitive or (guardrails.is_sensitive if guardrails else False)
    injection_detected = qualification.prompt_injection_detected or (
        guardrails.prompt_injection_detected if guardrails else False
    )

    # Sensitive cases are never sales-qualified: cap them to Cold.
    if is_sensitive:
        sensitivity_type = qualification.sensitivity_type or (guardrails.sensitivity_type if guardrails else "other")
        score = min(score, 15)
        breakdown["business_relevance"] = 0
        breakdown["customer_intent"] = 0
        negatives.append(f"Sensitive message ({sensitivity_type}) - escalated to a human")
        notes.append(f"Sensitive message ({sensitivity_type}): score capped at Cold and handed to a human.")
        category = LeadCategory.COLD
    elif qualification.intent in NON_SALES_INTENTS:
        score = min(score, 15)
        breakdown["business_relevance"] = 0
        breakdown["customer_intent"] = 0
        negatives.append(f"Non-sales intent ({qualification.intent.value}) - not a qualified sales lead")
        notes.append(f"Non-sales intent ({qualification.intent.value}): forced Cold.")
        category = LeadCategory.COLD
    else:
        category = _categorise(score, config)
        if injection_detected:
            capped = config.hot_threshold - 1
            if score > capped:
                score = capped
                category = _categorise(score, config)
                notes.append("Prompt-injection attempt detected: score capped below the Hot threshold.")
            negatives.append("Prompt-injection attempt detected in the message")

    reason = _build_reason(category, score, config, breakdown, weights, notes)
    return ScoreResult(
        score=score,
        category=category,
        reason=reason,
        confidence=round(qualification.confidence, 2),
        positive_signals=positives,
        negative_signals=negatives,
        breakdown=breakdown,
    )


def _categorise(score: int, config: ScoringConfig) -> LeadCategory:
    if score >= config.hot_threshold:
        return LeadCategory.HOT
    if score >= config.warm_threshold:
        return LeadCategory.WARM
    return LeadCategory.COLD


def _build_reason(
    category: LeadCategory,
    score: int,
    config: ScoringConfig,
    breakdown: dict[str, int],
    weights: ScoringWeights,
    notes: list[str],
) -> str:
    maximums = {
        "budget_fit": weights.budget_fit,
        "requirement_clarity": weights.requirement_clarity,
        "timeline_urgency": weights.timeline_urgency,
        "decision_authority": weights.decision_authority,
        "business_relevance": weights.business_relevance,
        "customer_intent": weights.customer_intent,
    }
    breakdown_text = ", ".join(
        f"{name} {breakdown[name]}/{maximums[name]}" for name in maximums
    )
    threshold_used = {
        LeadCategory.HOT: f"hot threshold {config.hot_threshold}",
        LeadCategory.WARM: f"warm threshold {config.warm_threshold}",
        LeadCategory.COLD: f"below warm threshold {config.warm_threshold}",
    }[category]
    reason = f"{category.value} lead (score {score}/100, {threshold_used}). Breakdown: {breakdown_text}."
    if notes:
        reason += " " + " ".join(notes)
    return reason
