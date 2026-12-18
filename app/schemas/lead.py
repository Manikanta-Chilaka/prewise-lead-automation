"""Pydantic schemas for webhook payloads, normalised leads and API responses."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.qualification import ContactPreference

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def _clean_optional_text(value: Any) -> Any:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return value


# ---------------------------------------------------------------------------
# Inbound webhook payloads
# ---------------------------------------------------------------------------
class InstagramSender(BaseModel):
    """Sender block of an Instagram webhook (mirrors the Meta messaging format)."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1, max_length=64)
    username: str | None = Field(default=None, max_length=128)


class InstagramMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    mid: str | None = Field(default=None, max_length=128)
    text: str | None = Field(default=None, max_length=4000)


class InstagramWebhookPayload(BaseModel):
    """Instagram DM / comment / lead-form webhook (simulator format).

    Meta-style shape: sender object + message object + top-level event id.
    Lead-form events may carry contact fields directly.
    """

    model_config = ConfigDict(extra="allow")

    object: Literal["instagram"] = "instagram"
    event_id: str = Field(min_length=3, max_length=128, description="Unique webhook event id (idempotency key)")
    event_type: Literal["dm", "comment", "lead_form"] = "dm"
    sender: InstagramSender
    recipient_id: str | None = Field(default=None, max_length=64)
    timestamp: int | str | None = None
    message: InstagramMessage | None = None
    comment_text: str | None = Field(default=None, max_length=4000)
    full_name: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    service_interest: str | None = Field(default=None, max_length=100)
    budget: str | None = Field(default=None, max_length=100)
    campaign: str | None = Field(default=None, max_length=100)

    @field_validator("full_name", "email", "phone", "comment_text", "service_interest", "budget", mode="before")
    @classmethod
    def clean_text(cls, value: Any) -> Any:
        return _clean_optional_text(value)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.lower()
        return cleaned if EMAIL_PATTERN.match(cleaned) else None

    @model_validator(mode="after")
    def require_message_content(self) -> "InstagramWebhookPayload":
        text = (self.message.text if self.message else None) or self.comment_text
        has_lead_form_data = self.event_type == "lead_form" and any(
            [self.full_name, self.email, self.phone, self.service_interest, self.budget]
        )
        if not text and not has_lead_form_data:
            raise ValueError("Instagram event must contain message.text, comment_text or lead_form fields.")
        return self


class WebsiteLeadPayload(BaseModel):
    """Website enquiry form submission."""

    model_config = ConfigDict(extra="allow")

    event_id: str = Field(min_length=3, max_length=128, description="Unique form submission id (idempotency key)")
    submitted_at: datetime | str | int | None = None
    name: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    company: str | None = Field(default=None, max_length=200)
    message: str = Field(min_length=1, max_length=4000)
    service_interest: str | None = Field(default=None, max_length=100)
    budget: str | None = Field(default=None, max_length=100)
    preferred_contact: str | None = Field(default=None, max_length=30)
    page_url: str | None = Field(default=None, max_length=255)

    @field_validator("name", "email", "phone", "company", "service_interest", "budget", "preferred_contact", mode="before")
    @classmethod
    def clean_text(cls, value: Any) -> Any:
        return _clean_optional_text(value)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.lower()
        if not EMAIL_PATTERN.match(cleaned):
            raise ValueError("Invalid email address.")
        return cleaned

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        digits = re.sub(r"\D", "", value)
        if not 7 <= len(digits) <= 15:
            raise ValueError("Phone number must contain 7 to 15 digits.")
        return value

    @field_validator("message")
    @classmethod
    def message_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message must not be blank.")
        return cleaned


# ---------------------------------------------------------------------------
# Internal normalised lead
# ---------------------------------------------------------------------------
class NormalizedLead(BaseModel):
    """Common shape every source is converted into before the workflow starts."""

    source: Literal["instagram", "website"]
    event_id: str
    external_lead_id: str | None = None
    sender_handle: str | None = None
    customer_name: str | None = None
    email: str | None = None
    phone: str | None = None
    company_name: str | None = None
    message: str
    declared_service: str | None = None
    declared_budget: str | None = None
    contact_preference: ContactPreference = ContactPreference.UNKNOWN
    submitted_at: datetime | None = None
    raw_payload: dict[str, Any] = Field(default_factory=dict)
    payload_hash: str = ""
    message_fingerprint: str = ""


# ---------------------------------------------------------------------------
# API responses
# ---------------------------------------------------------------------------
class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    channel: str
    direction: str
    message_type: str
    body: str
    status: str
    delivery_note: str | None = None
    created_at: datetime


class ActivityResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    activity_type: str
    description: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    action: str
    actor: str
    details: str
    created_at: datetime


class ReviewTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reason: str
    priority: str
    status: str
    assigned_to: str | None = None
    created_at: datetime
    resolved_at: datetime | None = None


class LeadSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    source: str
    customer_name: str | None = None
    company_name: str | None = None
    email: str | None = None
    phone: str | None = None
    status: str
    category: str | None = None
    score: int | None = None
    confidence: float | None = None
    needs_human_review: bool
    routing_action: str | None = None
    owner: str
    created_at: datetime
    updated_at: datetime


class LeadDetail(LeadSummary):
    """Full lead record including qualification, scoring explanation and history."""

    sender_handle: str | None = None
    external_lead_id: str | None = None
    company_location: str | None = None
    contact_preference: str
    original_message: str
    business_requirement: str | None = None
    service_required: str | None = None
    budget: str | None = None
    budget_band: str | None = None
    timeline: str | None = None
    timeline_band: str | None = None
    decision_authority: str | None = None
    intent: str | None = None
    missing_critical_info: list[str] = Field(default_factory=list)
    clarifying_questions: list[str] = Field(default_factory=list)
    score_reason: str | None = None
    positive_signals: list[str] = Field(default_factory=list)
    negative_signals: list[str] = Field(default_factory=list)
    score_breakdown: dict[str, Any] = Field(default_factory=dict)
    is_sensitive: bool
    sensitivity_type: str | None = None
    is_opt_out: bool
    is_spam: bool
    prompt_injection_detected: bool
    prompt_version: str | None = None
    llm_model: str | None = None
    extraction_fallback_used: bool
    message_count: int
    messages: list[MessageResponse] = Field(default_factory=list)
    review_tasks: list[ReviewTaskResponse] = Field(default_factory=list)


class LeadListResponse(BaseModel):
    total: int
    items: list[LeadSummary]


class IntakeResponse(BaseModel):
    """Returned by POST /leads/instagram and POST /leads/website."""

    lead: LeadDetail
    duplicate: bool = False
    idempotent_replay: bool = False
    message_sent: bool = False
    routing_action: str | None = None
    detail: str | None = None


class HistoryResponse(BaseModel):
    lead_id: str
    activities: list[ActivityResponse]
    audit_logs: list[AuditLogResponse]
    messages: list[MessageResponse]


class FollowUpResponse(BaseModel):
    lead_id: str
    sent: bool
    reason: str | None = None
    message: MessageResponse | None = None
    lead_status: str


class OptOutRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=255)
    channel: str | None = Field(default=None, max_length=30)


class HandoverRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=255)
    assigned_to: str | None = Field(default=None, max_length=80)
    priority: Literal["low", "medium", "high"] = "high"


class HealthResponse(BaseModel):
    status: str
    version: str
    environment: str
    database: str
    llm_mode: str
    llm_model: str
    prompt_version: str
