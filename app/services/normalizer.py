"""Normalisation: convert source-specific webhook payloads into one common
``NormalizedLead`` shape.

Instagram and website payloads look different, but every downstream step
(deduplication, AI qualification, scoring, routing) only understands
``NormalizedLead``. Adding a new source later means adding one adapter
function here.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

from app.ai.heuristics import (
    extract_contact_preference,
    extract_email,
    extract_phone,
    normalize_phone,
)
from app.core.exceptions import NormalizationError
from app.core.security import sanitize_message
from app.schemas.lead import (
    InstagramWebhookPayload,
    NormalizedLead,
    WebsiteLeadPayload,
)
from app.schemas.qualification import ContactPreference


def message_fingerprint(message: str) -> str:
    """Stable hash of the message text, used for content-based duplicate checks."""
    normalised = re.sub(r"[^a-z0-9]+", " ", message.lower()).strip()
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:32]


def payload_hash(raw_payload: dict[str, Any]) -> str:
    """Hash of the raw payload for audit/debugging."""
    canonical = json.dumps(raw_payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_timestamp(value: Any) -> datetime | None:
    """Best-effort conversion of a webhook timestamp into an aware datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 1_000_000_000_000 else value
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit():
            return parse_timestamp(int(text))
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def parse_contact_preference(value: str | None) -> ContactPreference:
    if not value:
        return ContactPreference.UNKNOWN
    cleaned = value.strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {
        "call": ContactPreference.PHONE,
        "phone_call": ContactPreference.PHONE,
        "telephone": ContactPreference.PHONE,
        "sms": ContactPreference.PHONE,
        "whatsapp": ContactPreference.WHATSAPP,
        "whats_app": ContactPreference.WHATSAPP,
        "e_mail": ContactPreference.EMAIL,
        "mail": ContactPreference.EMAIL,
        "instagram": ContactPreference.INSTAGRAM_DM,
        "insta": ContactPreference.INSTAGRAM_DM,
        "dm": ContactPreference.INSTAGRAM_DM,
        "instagram_dm": ContactPreference.INSTAGRAM_DM,
        "email": ContactPreference.EMAIL,
        "phone": ContactPreference.PHONE,
    }
    return aliases.get(cleaned, ContactPreference.UNKNOWN)


def normalize_instagram_payload(payload: InstagramWebhookPayload) -> NormalizedLead:
    """Adapter for Instagram DM / comment / lead-form events."""
    raw_payload = payload.model_dump(mode="json")

    text = ""
    if payload.message and payload.message.text:
        text = payload.message.text
    elif payload.comment_text:
        text = payload.comment_text

    if payload.event_type == "lead_form":
        form_parts: list[str] = []
        if text:
            form_parts.append(text)
        if payload.service_interest:
            form_parts.append(f"Service interest: {payload.service_interest}")
        if payload.budget:
            form_parts.append(f"Budget: {payload.budget}")
        text = ". ".join(form_parts) if form_parts else "Lead form submission from Instagram."

    message = sanitize_message(text)
    if not message:
        raise NormalizationError("Instagram event does not contain any message text.")

    email = payload.email or extract_email(message)
    phone = normalize_phone(payload.phone) or extract_phone(message)

    message_preference = extract_contact_preference(message)
    if message_preference != ContactPreference.UNKNOWN:
        contact_preference = message_preference
    elif payload.event_type in {"dm", "comment"}:
        contact_preference = ContactPreference.INSTAGRAM_DM
    else:
        contact_preference = ContactPreference.UNKNOWN

    return NormalizedLead(
        source="instagram",
        event_id=payload.event_id,
        external_lead_id=payload.sender.id,
        sender_handle=payload.sender.username,
        customer_name=payload.full_name,
        email=email,
        phone=phone,
        company_name=None,
        message=message,
        declared_service=payload.service_interest,
        declared_budget=payload.budget,
        contact_preference=contact_preference,
        submitted_at=parse_timestamp(payload.timestamp),
        raw_payload=raw_payload,
        payload_hash=payload_hash(raw_payload),
        message_fingerprint=message_fingerprint(message),
    )


def normalize_website_payload(payload: WebsiteLeadPayload) -> NormalizedLead:
    """Adapter for website enquiry form submissions."""
    raw_payload = payload.model_dump(mode="json")
    message = sanitize_message(payload.message)
    if not message:
        raise NormalizationError("Website enquiry message is empty.")

    email = payload.email or extract_email(message)
    phone = normalize_phone(payload.phone) or extract_phone(message)
    if not email and not phone:
        raise NormalizationError("Website lead must contain a usable email address or phone number.")

    return NormalizedLead(
        source="website",
        event_id=payload.event_id,
        external_lead_id=None,
        sender_handle=None,
        customer_name=payload.name,
        email=email,
        phone=phone,
        company_name=payload.company,
        message=message,
        declared_service=payload.service_interest,
        declared_budget=payload.budget,
        contact_preference=parse_contact_preference(payload.preferred_contact),
        submitted_at=parse_timestamp(payload.submitted_at),
        raw_payload=raw_payload,
        payload_hash=payload_hash(raw_payload),
        message_fingerprint=message_fingerprint(message),
    )
