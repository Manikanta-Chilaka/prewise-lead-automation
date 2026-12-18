"""Routing: decide what should happen to a qualified, scored lead.

Priority order is the core safety rule. The first matching rule wins:

1. Opt-out            -> stop all automation, status Opted-out
2. Sensitive          -> immediate human handover (complaint/legal/abusive/human request)
3. Prompt injection   -> human review, no automated sales action
4. Low confidence     -> human review (uncertain extraction / fallback used)
5. Hot                -> consultation invitation
6. Warm               -> personalised follow-up
7. Cold               -> nurture message, or park if non-sales intent (spam/job/vendor)
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.config import Settings
from app.core.security import TextGuardrailResult
from app.schemas.qualification import Intent, QualificationResult
from app.services.scoring import LeadCategory, ScoreResult


class RoutingAction(str, Enum):
    OPT_OUT = "opt_out"
    HANDOVER_SENSITIVE = "handover_sensitive"
    HANDOVER_SUSPICIOUS = "handover_suspicious"
    HANDOVER_LOW_CONFIDENCE = "handover_low_confidence"
    HOT_CONSULTATION = "hot_consultation"
    WARM_FOLLOWUP = "warm_followup"
    COLD_NURTURE = "cold_nurture"
    COLD_PARK = "cold_park"


PARK_INTENTS = {
    Intent.SPAM,
    Intent.JOB_OR_INTERNSHIP,
    Intent.PARTNERSHIP_OR_VENDOR,
}


@dataclass
class RoutingDecision:
    action: RoutingAction
    needs_human_review: bool = False
    review_reason: str | None = None
    review_priority: str | None = None
    owner: str | None = None
    detail: str = ""


def decide_routing(
    *,
    qualification: QualificationResult,
    score: ScoreResult,
    guardrails: TextGuardrailResult,
    extraction_fallback_used: bool,
    settings: Settings,
) -> RoutingDecision:
    """Return the routing decision for a qualified, scored lead."""
    # 1. Opt-out always wins: no automated message, lead is suppressed.
    if guardrails.is_opt_out or qualification.is_opt_out or qualification.intent == Intent.OPT_OUT:
        return RoutingDecision(
            action=RoutingAction.OPT_OUT,
            detail="Customer asked not to be contacted. All automated messages are suppressed.",
        )

    # 2. Sensitive cases are handed to a human immediately, before any sales logic.
    if guardrails.is_sensitive or qualification.is_sensitive:
        sensitivity_type = qualification.sensitivity_type or guardrails.sensitivity_type or "other"
        return RoutingDecision(
            action=RoutingAction.HANDOVER_SENSITIVE,
            needs_human_review=True,
            review_reason="sensitive_message",
            review_priority="high",
            owner="human_support_queue",
            detail=f"Sensitive message ({sensitivity_type}) requires immediate human handling. No automated sales message sent.",
        )

    # 3. Prompt-injection attempts are not trusted with automated outreach.
    if guardrails.prompt_injection_detected or qualification.prompt_injection_detected:
        return RoutingDecision(
            action=RoutingAction.HANDOVER_SUSPICIOUS,
            needs_human_review=True,
            review_reason="prompt_injection_suspected",
            review_priority="medium",
            owner="human_review_queue",
            detail="Prompt-injection attempt detected. Score capped and no automated sales action taken.",
        )

    # 4. Low confidence or extraction fallback -> human review.
    if extraction_fallback_used or qualification.confidence < settings.confidence_review_threshold:
        review_reason = "extraction_fallback" if extraction_fallback_used else "low_confidence"
        return RoutingDecision(
            action=RoutingAction.HANDOVER_LOW_CONFIDENCE,
            needs_human_review=True,
            review_reason=review_reason,
            review_priority="medium",
            owner="human_review_queue",
            detail=(
                f"Qualification confidence {qualification.confidence:.2f} is below the review "
                f"threshold {settings.confidence_review_threshold:.2f}. Human review required."
            ),
        )

    # 5-7. Category-based sales actions.
    if score.category == LeadCategory.HOT:
        return RoutingDecision(
            action=RoutingAction.HOT_CONSULTATION,
            detail="Hot lead: send a consultation invitation. The human team confirms the actual meeting slot.",
        )
    if score.category == LeadCategory.WARM:
        return RoutingDecision(
            action=RoutingAction.WARM_FOLLOWUP,
            detail="Warm lead: send a personalised follow-up (with clarifying questions if information is missing).",
        )

    if qualification.intent in PARK_INTENTS:
        return RoutingDecision(
            action=RoutingAction.COLD_PARK,
            detail=f"Cold lead with non-sales intent ({qualification.intent.value}): parked, no automated outreach.",
        )
    return RoutingDecision(
        action=RoutingAction.COLD_NURTURE,
        detail="Cold lead: send a low-touch nurture message (with clarifying questions if information is missing).",
    )
