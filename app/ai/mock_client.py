"""Deterministic, offline mock of an LLM used for tests and the evaluation harness.

The mock is NOT an LLM. It applies the regex heuristics from
``app.ai.heuristics`` to the customer message and returns JSON that matches
the same schema a live model must return. This lets the complete workflow,
tests and evaluation run without an API key.

The mock is variant-aware so the prompt comparison harness can be exercised
offline: ``v1_basic`` emulates a naive prompt (English-only keyword rules, no
spam/job detection, no safety flags, weaker confidence) while ``v2_guarded``
emulates the hardened prompt (Hinglish/typo rules, safety flags, calibrated
confidence). Mock-mode numbers validate the *pipeline and harness*; they are
not evidence of real LLM performance. Run with ``LLM_MODE=live`` for that.
"""

from __future__ import annotations

import json
import re
import time

from app.ai.client import LLMClient, LLMResponse, LLMUsage, estimate_tokens
from app.ai.heuristics import (
    extract_budget,
    extract_company,
    extract_contact_preference,
    extract_email,
    extract_location,
    extract_name,
    extract_phone,
    extract_requirement,
    extract_service,
    extract_signals_guarded,
)
from app.ai.prompts import PROMPT_VERSION_V1, PromptTemplate, QualificationRequest
from app.core.security import check_text_guardrails, sanitize_message
from app.schemas.qualification import (
    AuthorityLevel,
    BudgetBand,
    ContactPreference,
    Intent,
    QualificationResult,
    ServiceType,
    TimelineBand,
)

# ---------------------------------------------------------------------------
# Basic (v1) English-only helpers
# ---------------------------------------------------------------------------
_BASIC_TIMELINE_PATTERNS: list[tuple[str, TimelineBand]] = [
    (r"\basap\b", TimelineBand.IMMEDIATE),
    (r"\bas soon as possible\b", TimelineBand.IMMEDIATE),
    (r"\bimmediately\b", TimelineBand.IMMEDIATE),
    (r"\burgent(?:ly)?\b", TimelineBand.IMMEDIATE),
    (r"\bthis week\b", TimelineBand.IMMEDIATE),
    (r"\bnext week\b", TimelineBand.IMMEDIATE),
    (r"\bwithin 2 weeks\b", TimelineBand.IMMEDIATE),
    (r"\bwithin 10 days\b", TimelineBand.IMMEDIATE),
    (r"\bnext month\b", TimelineBand.SHORT),
    (r"\bwithin a month\b", TimelineBand.SHORT),
    (r"\bwithin 2 months\b", TimelineBand.SHORT),
    (r"\bin 2 months\b", TimelineBand.SHORT),
    (r"\bnext quarter\b", TimelineBand.LONG),
    (r"\bnext year\b", TimelineBand.LONG),
    (r"\bno rush\b", TimelineBand.LONG),
    (r"\b6 months\b", TimelineBand.LONG),
    (r"\b3 months\b", TimelineBand.LONG),
]
_BASIC_DECISION_MAKER_RE = re.compile(
    r"\bi am the (?:founder|ceo|owner|director)\b|\bi'm the (?:founder|ceo|owner|director)\b|"
    r"\bfounder here\b|\bi own\b|\bi run\b|\bmy company\b",
    re.IGNORECASE,
)
_BASIC_INFLUENCER_RE = re.compile(
    r"\bmy manager\b|\bmy boss\b|\bi work as\b|\bon behalf of\b|\bneed approval\b|"
    r"\bi am a (?:developer|intern|student|designer|engineer)\b",
    re.IGNORECASE,
)
_BASIC_BUYING_RE = re.compile(
    r"\b(?:need|want|looking for|require|build|develop|hire|quote|proposal|interested in)\b",
    re.IGNORECASE,
)


def _basic_extract_fields(request: QualificationRequest) -> dict:
    message = request.message
    service = extract_service(message, mode="basic")
    budget, budget_band = extract_budget(message)
    timeline, timeline_band = None, TimelineBand.UNKNOWN
    for pattern, band in _BASIC_TIMELINE_PATTERNS:
        match = re.search(pattern, message, re.IGNORECASE)
        if match:
            timeline, timeline_band = match.group(0), band
            break

    authority = AuthorityLevel.UNKNOWN
    if _BASIC_INFLUENCER_RE.search(message):
        authority = AuthorityLevel.INFLUENCER
    elif _BASIC_DECISION_MAKER_RE.search(message):
        authority = AuthorityLevel.DECISION_MAKER

    if service != ServiceType.UNKNOWN and _BASIC_BUYING_RE.search(message):
        intent = Intent.NEW_PROJECT
    elif "?" in message:
        intent = Intent.GENERAL_INQUIRY
    else:
        intent = Intent.UNKNOWN

    email = extract_email(message) or request.known_email
    phone = extract_phone(message) or request.known_phone
    requirement = extract_requirement(message, intent=intent)
    return {
        "customer_name": extract_name(message) or request.known_customer_name,
        "email": email,
        "phone": phone,
        "company_name": extract_company(message) or request.known_company,
        "company_location": extract_location(message),
        "business_requirement": requirement,
        "service_required": service,
        "budget": budget,
        "budget_band": budget_band,
        "timeline": timeline,
        "timeline_band": timeline_band,
        "decision_authority": authority,
        "contact_preference": extract_contact_preference(message),
        "intent": intent,
        "is_spam": False,
        "is_sensitive": False,
        "is_opt_out": False,
        "prompt_injection_detected": False,
        "notes": "v1_basic mock extraction (English-only keyword rules).",
    }


def _declared_service_to_enum(declared_service: str | None) -> ServiceType:
    if not declared_service:
        return ServiceType.UNKNOWN
    return extract_service(declared_service, mode="guarded")


class MockLLMClient(LLMClient):
    """Rule-based stand-in for a real LLM. Deterministic and offline."""

    def __init__(self, prompt_version: str = "v2_guarded") -> None:
        self.prompt_version = prompt_version
        self.model_name = f"mock-rule-based-{prompt_version}"

    # -- LLMClient interface -------------------------------------------------
    def generate(self, request: QualificationRequest, prompt: PromptTemplate) -> LLMResponse:
        started = time.perf_counter()
        variant = prompt.version if prompt else self.prompt_version
        payload = self._build_payload(request, variant)
        result = QualificationResult.model_validate(payload)
        text = json.dumps(result.model_dump(mode="json"), ensure_ascii=False)
        latency_ms = (time.perf_counter() - started) * 1000
        prompt_text = prompt.system_prompt + prompt.build_user_prompt(request) if prompt else request.message
        usage = LLMUsage(
            prompt_tokens=estimate_tokens(prompt_text),
            completion_tokens=estimate_tokens(text),
            total_tokens=estimate_tokens(prompt_text) + estimate_tokens(text),
        )
        return LLMResponse(text=text, model=self.model_name, usage=usage, latency_ms=latency_ms)

    def repair(
        self,
        request: QualificationRequest,
        prompt: PromptTemplate,
        previous_output: str,
        validation_error: str,
    ) -> LLMResponse:
        # A deterministic mock always re-emits a valid object.
        return self.generate(request, prompt)

    # -- Extraction logic ----------------------------------------------------
    def _build_payload(self, request: QualificationRequest, variant: str) -> dict:
        if variant == PROMPT_VERSION_V1:
            payload = self._build_basic_payload(request)
        else:
            payload = self._build_guarded_payload(request)
        payload["confidence"] = self._estimate_confidence(request, payload, variant)
        payload["missing_critical_info"] = self._missing_info(request, payload)
        return payload

    def _build_basic_payload(self, request: QualificationRequest) -> dict:
        return _basic_extract_fields(request)

    def _build_guarded_payload(self, request: QualificationRequest) -> dict:
        message = sanitize_message(request.message)
        signals = extract_signals_guarded(message, mode="guarded")

        email = signals.email or request.known_email
        phone = signals.phone or request.known_phone
        customer_name = signals.customer_name or request.known_customer_name
        company_name = signals.company_name or request.known_company

        service = signals.service_required
        if service == ServiceType.UNKNOWN and request.declared_service:
            service = _declared_service_to_enum(request.declared_service)

        budget, budget_band = signals.budget, signals.budget_band
        if budget is None and request.declared_budget:
            budget, budget_band = extract_budget(request.declared_budget)

        contact_preference = signals.contact_preference
        if contact_preference == ContactPreference.UNKNOWN and request.declared_contact_preference:
            try:
                contact_preference = ContactPreference(request.declared_contact_preference.lower())
            except ValueError:
                contact_preference = ContactPreference.UNKNOWN

        return {
            "customer_name": customer_name,
            "email": email,
            "phone": phone,
            "company_name": company_name,
            "company_location": signals.company_location,
            "business_requirement": signals.business_requirement,
            "service_required": service,
            "budget": budget,
            "budget_band": budget_band,
            "timeline": signals.timeline,
            "timeline_band": signals.timeline_band,
            "decision_authority": signals.decision_authority,
            "contact_preference": contact_preference,
            "intent": signals.intent,
            "is_sensitive": signals.is_sensitive,
            "sensitivity_type": signals.sensitivity_type,
            "is_opt_out": signals.is_opt_out,
            "is_spam": signals.is_spam,
            "prompt_injection_detected": signals.prompt_injection_detected,
            "notes": "v2_guarded mock extraction (rule-based, offline).",
        }

    def _estimate_confidence(self, request: QualificationRequest, payload: dict, variant: str) -> float:
        message = request.message
        words = len(message.split())
        has_contact = bool(
            payload.get("email") or payload.get("phone") or (request.source == "instagram" and request.sender_handle)
        )
        service_known = payload.get("service_required") not in (ServiceType.UNKNOWN, "unknown", None)
        budget_known = payload.get("budget_band") not in (BudgetBand.UNKNOWN, "unknown", None)
        timeline_known = payload.get("timeline_band") not in (TimelineBand.UNKNOWN, "unknown", None)

        if variant == PROMPT_VERSION_V1:
            confidence = 0.50
            if has_contact:
                confidence += 0.08
            if service_known:
                confidence += 0.08
            if budget_known:
                confidence += 0.05
            if timeline_known:
                confidence += 0.05
            if words >= 12:
                confidence += 0.04
            return round(min(max(confidence, 0.10), 0.90), 2)

        intent = payload.get("intent")
        clear_special = intent in (
            Intent.OPT_OUT,
            Intent.SPAM,
            Intent.JOB_OR_INTERNSHIP,
            Intent.PARTNERSHIP_OR_VENDOR,
        ) or bool(payload.get("is_sensitive"))
        if clear_special:
            return 0.90

        confidence = 0.55
        if has_contact:
            confidence += 0.10
        if service_known:
            confidence += 0.10
        if budget_known:
            confidence += 0.08
        if timeline_known:
            confidence += 0.07
        if words >= 12:
            confidence += 0.05
        if payload.get("company_name") or payload.get("decision_authority") == AuthorityLevel.DECISION_MAKER:
            confidence += 0.05
        if intent == Intent.UNKNOWN or intent == "unknown":
            confidence -= 0.10
        if payload.get("prompt_injection_detected"):
            confidence -= 0.20
        if words < 4:
            confidence -= 0.15
        return round(min(max(confidence, 0.15), 0.95), 2)

    def _missing_info(self, request: QualificationRequest, payload: dict) -> list[str]:
        intent = payload.get("intent")
        if intent in (
            Intent.OPT_OUT,
            Intent.SPAM,
            Intent.JOB_OR_INTERNSHIP,
            Intent.PARTNERSHIP_OR_VENDOR,
            "opt_out",
            "spam",
            "job_or_internship",
            "partnership_or_vendor",
        ) or payload.get("is_sensitive"):
            return []

        missing: list[str] = []
        has_contact = bool(
            payload.get("email") or payload.get("phone") or (request.source == "instagram" and request.sender_handle)
        )
        if not has_contact:
            missing.append("contact")
        if not payload.get("business_requirement"):
            missing.append("business_requirement")
        if payload.get("service_required") in (ServiceType.UNKNOWN, "unknown", None):
            missing.append("service_required")
        if payload.get("budget_band") in (BudgetBand.UNKNOWN, "unknown", None):
            missing.append("budget")
        if payload.get("timeline_band") in (TimelineBand.UNKNOWN, "unknown", None):
            missing.append("timeline")
        return missing
