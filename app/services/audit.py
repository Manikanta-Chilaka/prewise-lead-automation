"""Activity history, audit logging and the failed-event queue.

* ``Activity``  - business timeline shown in the CRM/dashboard.
* ``AuditLog``  - technical trail of actions, with PII masked before storage.
* ``FailedEvent`` - persistent error queue for LLM/delivery/database failures.

If the database itself is unavailable, :func:`append_failed_event_fallback`
writes the event to a JSONL file so the failure is never silently lost.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.security import mask_pii
from app.models.lead import Activity, AuditLog, FailedEvent


def mask_structure(value: Any) -> Any:
    """Recursively mask emails/phones inside dicts, lists and strings."""
    if isinstance(value, str):
        return mask_pii(value)
    if isinstance(value, dict):
        return {key: mask_structure(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask_structure(item) for item in value]
    return value


def record_activity(
    db: Session,
    lead_id: str,
    activity_type: str,
    description: str,
    details: dict[str, Any] | None = None,
) -> Activity:
    """Append a business event to the lead's activity history."""
    activity = Activity(
        lead_id=lead_id,
        activity_type=activity_type,
        description=description,
        details=mask_structure(details or {}),
    )
    db.add(activity)
    return activity


def record_audit(
    db: Session,
    action: str,
    *,
    lead_id: str | None = None,
    actor: str = "system",
    details: str | dict[str, Any] | None = None,
) -> AuditLog:
    """Append a technical audit record. Details are masked before storage."""
    if details is None:
        details_text = ""
    elif isinstance(details, str):
        details_text = mask_pii(details)
    else:
        details_text = mask_pii(json.dumps(mask_structure(details), default=str, ensure_ascii=False))

    audit = AuditLog(lead_id=lead_id, action=action, actor=actor, details=details_text)
    db.add(audit)
    return audit


def record_failed_event(
    db: Session,
    event_type: str,
    error_message: str,
    *,
    lead_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> FailedEvent:
    """Add an entry to the persistent error queue."""
    failed_event = FailedEvent(
        event_type=event_type,
        lead_id=lead_id,
        payload=mask_structure(payload or {}),
        error_message=mask_pii(error_message),
        status="pending",
    )
    db.add(failed_event)
    return failed_event


def append_failed_event_fallback(
    event_type: str,
    error_message: str,
    *,
    lead_id: str | None = None,
    payload: dict[str, Any] | None = None,
    path: str | None = None,
) -> None:
    """Write a failed event to a JSONL file when the database is unavailable."""
    fallback_path = Path(path or get_settings().failed_events_fallback_path)
    fallback_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_type": event_type,
        "lead_id": lead_id,
        "error_message": mask_pii(error_message),
        "payload": mask_structure(payload or {}),
    }
    with fallback_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")
