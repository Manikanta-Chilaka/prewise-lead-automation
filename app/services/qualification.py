"""AI qualification service.

Wraps the AI extractor with business rules that must hold regardless of what
the LLM returns:

* deterministic guardrail flags (opt-out, sensitive, prompt injection) override
  or supplement the model's flags;
* facts supplied by the source form (name, email, phone, company, declared
  budget/service) are used only when the model did not find them in the text;
* missing-information lists and clarifying questions are generated in Python
  (deterministic, max two questions);
* the original message is never modified or merged into extracted fields.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.ai.client import LLMClient
from app.ai.extractor import ExtractionOutcome, extract_qualification
from app.ai.heuristics import extract_budget, extract_service, extract_timeline
from app.ai.prompts import QualificationRequest, get_prompt
from app.config import Settings
from app.core.security import TextGuardrailResult, check_text_guardrails, sanitize_message
from app.schemas.lead import NormalizedLead
from app.schemas.qualification import (
    BudgetBand,
    ContactPreference,
    Intent,
    QualificationResult,
    ServiceType,
    TimelineBand,
)

CLARIFYING_QUESTIONS: dict[str, str] = {
    "contact": "What is the best email address or phone number to reach you on?",
    "service_required": "Which service are you looking for - for example a website, mobile app, AI automation, cloud, or data analytics?",
    "business_requirement": "Could you briefly describe what you want to build or improve?",
    "budget": "Do you have a budget range in mind for this project?",
    "timeline": "When would you like to get started, and is there a deadline?",
}
CLARIFYING_PRIORITY = ["contact", "service_required", "business_requirement", "budget", "timeline"]
MAX_CLARIFYING_QUESTIONS = 2

NON_ENQUIRY_INTENTS = {
    Intent.SPAM,
    Intent.JOB_OR_INTERNSHIP,
    Intent.PARTNERSHIP_OR_VENDOR,
    Intent.OPT_OUT,
}


@dataclass
class QualificationOutcome:
    """Validated qualification plus deterministic guardrail context."""

    result: QualificationResult
    guardrails: TextGuardrailResult
    extraction: ExtractionOutcome
    missing_critical_info: list[str]
    clarifying_questions: list[str]


def compute_missing_critical_info(result: QualificationResult, *, has_contact: bool) -> list[str]:
    """List the critical fields that are still missing after extraction."""
    if result.is_opt_out or result.is_sensitive or result.intent in NON_ENQUIRY_INTENTS:
        return []

    missing: list[str] = []
    if not (has_contact or result.email or result.phone):
        missing.append("contact")
    if not result.business_requirement:
        missing.append("business_requirement")
    if result.service_required == ServiceType.UNKNOWN:
        missing.append("service_required")
    if result.budget_band == BudgetBand.UNKNOWN:
        missing.append("budget")
    if result.timeline_band == TimelineBand.UNKNOWN:
        missing.append("timeline")
    return missing


def build_clarifying_questions(missing_critical_info: list[str]) -> list[str]:
    """Turn missing fields into at most two clarifying questions."""
    ordered = [name for name in CLARIFYING_PRIORITY if name in missing_critical_info]
    return [CLARIFYING_QUESTIONS[name] for name in ordered[:MAX_CLARIFYING_QUESTIONS]]


def _apply_guardrail_overrides(result: QualificationResult, guardrails: TextGuardrailResult) -> None:
    """Deterministic safety flags always win over the LLM's own flags."""
    if guardrails.is_opt_out:
        result.is_opt_out = True
        result.intent = Intent.OPT_OUT
        result.is_sensitive = False
        result.sensitivity_type = None
    elif guardrails.is_sensitive:
        result.is_sensitive = True
        result.sensitivity_type = guardrails.sensitivity_type or result.sensitivity_type or "other"
        if guardrails.sensitivity_type in {"legal", "complaint", "abusive"} and result.intent not in NON_ENQUIRY_INTENTS:
            result.intent = Intent.SUPPORT_OR_COMPLAINT

    if guardrails.prompt_injection_detected:
        result.prompt_injection_detected = True

    if result.is_spam and result.intent not in NON_ENQUIRY_INTENTS:
        result.intent = Intent.SPAM
    if result.intent == Intent.OPT_OUT:
        result.is_opt_out = True


def _merge_known_fields(result: QualificationResult, normalized: NormalizedLead) -> None:
    """Fill gaps with facts supplied by the source form (never overrides the LLM)."""
    result.customer_name = result.customer_name or normalized.customer_name
    result.email = result.email or normalized.email
    result.phone = result.phone or normalized.phone
    result.company_name = result.company_name or normalized.company_name

    if result.contact_preference == ContactPreference.UNKNOWN and normalized.contact_preference != ContactPreference.UNKNOWN:
        result.contact_preference = normalized.contact_preference

    if result.service_required == ServiceType.UNKNOWN and normalized.declared_service:
        result.service_required = extract_service(normalized.declared_service, mode="guarded")

    if result.budget is None and normalized.declared_budget:
        budget, band = extract_budget(normalized.declared_budget)
        if budget:
            result.budget = budget
            if band != BudgetBand.UNKNOWN:
                result.budget_band = band


def _backfill_bands(result: QualificationResult) -> None:
    """If the LLM quoted raw budget/timeline text but left the band empty,
    derive the band with the deterministic parsers."""
    if result.budget is None:
        result.budget_band = BudgetBand.UNKNOWN
    elif result.budget_band == BudgetBand.UNKNOWN:
        _, band = extract_budget(result.budget)
        result.budget_band = band

    if result.timeline is None:
        result.timeline_band = TimelineBand.UNKNOWN
    elif result.timeline_band == TimelineBand.UNKNOWN:
        _, band = extract_timeline(result.timeline)
        result.timeline_band = band


def run_qualification(
    normalized: NormalizedLead,
    client: LLMClient,
    settings: Settings,
) -> QualificationOutcome:
    """Run AI qualification for one normalised lead and apply business rules."""
    message = sanitize_message(normalized.message)
    guardrails = check_text_guardrails(message)

    request = QualificationRequest(
        source=normalized.source,
        message=message,
        sender_handle=normalized.sender_handle,
        known_customer_name=normalized.customer_name,
        known_email=normalized.email,
        known_phone=normalized.phone,
        known_company=normalized.company_name,
        declared_service=normalized.declared_service,
        declared_budget=normalized.declared_budget,
        declared_contact_preference=(
            normalized.contact_preference.value
            if normalized.contact_preference != ContactPreference.UNKNOWN
            else None
        ),
    )

    prompt = get_prompt(settings.prompt_version)
    extraction = extract_qualification(
        request,
        client,
        prompt,
        max_retries=settings.llm_max_retries,
        backoff_seconds=settings.llm_retry_backoff_seconds,
    )

    result = extraction.result.model_copy(deep=True)
    _apply_guardrail_overrides(result, guardrails)
    _merge_known_fields(result, normalized)
    _backfill_bands(result)

    has_contact = bool(
        result.email
        or result.phone
        or normalized.sender_handle
        or normalized.external_lead_id
    )
    missing = compute_missing_critical_info(result, has_contact=has_contact)
    questions = build_clarifying_questions(missing)
    result.missing_critical_info = missing

    return QualificationOutcome(
        result=result,
        guardrails=guardrails,
        extraction=extraction,
        missing_critical_info=missing,
        clarifying_questions=questions,
    )
