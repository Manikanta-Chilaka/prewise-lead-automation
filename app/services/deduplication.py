"""Idempotency and duplicate detection.

Two different problems are solved here:

1. **Idempotency** - the same webhook event (same ``source`` + ``event_id``)
   delivered twice must not create a second lead or trigger a second action.
   We keep a ``webhook_events`` row for every processed event.

2. **Duplicate leads** - a different event (new ``event_id``) that clearly
   belongs to an existing lead: same email, same phone, or the same message
   text from the same contact. Instagram and website submissions are compared
   against each other, so cross-channel duplicates are caught too.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.heuristics import phone_match_key
from app.models.lead import Lead, WebhookEvent
from app.schemas.lead import NormalizedLead
from app.services.normalizer import message_fingerprint


@dataclass
class DuplicateMatch:
    lead: Lead
    reason: str


def find_processed_event(db: Session, source: str, event_id: str) -> WebhookEvent | None:
    """Return the webhook event row if this (source, event_id) was already handled."""
    return db.scalar(
        select(WebhookEvent).where(
            WebhookEvent.source == source,
            WebhookEvent.event_id == event_id,
        )
    )


def find_duplicate_lead(db: Session, normalized: NormalizedLead) -> DuplicateMatch | None:
    """Find an existing lead that this submission duplicates, if any."""
    # 1. Same email address (case-insensitive; emails are stored lower-case).
    if normalized.email:
        lead = db.scalar(
            select(Lead)
            .where(Lead.email == normalized.email.lower())
            .order_by(Lead.created_at.asc())
            .limit(1)
        )
        if lead is not None:
            return DuplicateMatch(lead=lead, reason="same_email")

    # 2. Same phone number (compared on the last 10 digits so +91 / spaces /
    #    hyphens do not matter).
    phone_key = phone_match_key(normalized.phone)
    if phone_key:
        lead = db.scalar(
            select(Lead)
            .where(Lead.phone.is_not(None), Lead.phone.like(f"%{phone_key}"))
            .order_by(Lead.created_at.asc())
            .limit(1)
        )
        if lead is not None:
            return DuplicateMatch(lead=lead, reason="same_phone")

    # 3. Same source contact (e.g. Instagram sender id) AND same message text.
    if normalized.external_lead_id and len(normalized.message) >= 10:
        lead = db.scalar(
            select(Lead)
            .where(
                Lead.external_lead_id == normalized.external_lead_id,
                Lead.original_message == normalized.message,
            )
            .order_by(Lead.created_at.asc())
            .limit(1)
        )
        if lead is not None:
            return DuplicateMatch(lead=lead, reason="same_source_contact_and_message")

    # 4. Same message text submitted through a different channel/event.
    if len(normalized.message) >= 10:
        fingerprint = normalized.message_fingerprint
        candidates = db.scalars(select(Lead).order_by(Lead.created_at.asc())).all()
        for lead in candidates:
            if message_fingerprint(lead.original_message) == fingerprint:
                return DuplicateMatch(lead=lead, reason="same_message_text")

    return None
