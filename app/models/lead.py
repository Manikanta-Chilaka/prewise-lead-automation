"""SQLAlchemy ORM models (the CRM database layer).

Design notes
------------
* ``Lead`` is the central table. Child tables (activities, messages, review
  tasks, audit logs) point at it with a foreign key and are loaded through
  relationships.
* Enum-like values are stored as plain strings. This keeps the schema portable
  between SQLite and PostgreSQL/Supabase without database-specific ENUM types.
* Only standard SQLAlchemy types are used (no SQLite-only features), so moving
  to PostgreSQL only requires changing ``DATABASE_URL``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.database import Base


def utcnow() -> datetime:
    """Timezone-aware UTC timestamp used as the default for every timestamp column."""
    return datetime.now(timezone.utc)


class Lead(Base):
    """A single inbound enquiry and everything we know about it."""

    __tablename__ = "leads"

    # Identity and source
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    external_lead_id: Mapped[str | None] = mapped_column(String(128), index=True)
    sender_handle: Mapped[str | None] = mapped_column(String(128))

    # Contact details
    customer_name: Mapped[str | None] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(255), index=True)
    phone: Mapped[str | None] = mapped_column(String(32), index=True)
    company_name: Mapped[str | None] = mapped_column(String(200))
    company_location: Mapped[str | None] = mapped_column(String(120))
    contact_preference: Mapped[str] = mapped_column(String(30), default="unknown", nullable=False)

    # Original customer message is always kept separate from extracted fields.
    original_message: Mapped[str] = mapped_column(Text, nullable=False)

    # Workflow state
    status: Mapped[str] = mapped_column(String(30), default="New", nullable=False, index=True)
    owner: Mapped[str] = mapped_column(String(80), default="unassigned", nullable=False)
    routing_action: Mapped[str | None] = mapped_column(String(40))

    # Qualification (extracted) fields
    business_requirement: Mapped[str | None] = mapped_column(Text)
    service_required: Mapped[str | None] = mapped_column(String(40))
    budget: Mapped[str | None] = mapped_column(String(200))
    budget_band: Mapped[str | None] = mapped_column(String(20))
    timeline: Mapped[str | None] = mapped_column(String(200))
    timeline_band: Mapped[str | None] = mapped_column(String(20))
    decision_authority: Mapped[str | None] = mapped_column(String(20))
    intent: Mapped[str | None] = mapped_column(String(30))
    missing_critical_info: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    clarifying_questions: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)

    # Scoring output
    category: Mapped[str | None] = mapped_column(String(10), index=True)
    score: Mapped[int | None] = mapped_column(Integer)
    score_reason: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    positive_signals: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    negative_signals: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    score_breakdown: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    # Guardrail and review flags
    is_sensitive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sensitivity_type: Mapped[str | None] = mapped_column(String(40))
    is_opt_out: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_spam: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    prompt_injection_detected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    needs_human_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)

    # Provenance / debugging
    prompt_version: Mapped[str | None] = mapped_column(String(30))
    llm_model: Mapped[str | None] = mapped_column(String(120))
    extraction_fallback_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Message limit counter (outbound messages successfully delivered)
    message_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    # Relationships
    activities: Mapped[list[Activity]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="Activity.id"
    )
    messages: Mapped[list[Message]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="Message.id"
    )
    review_tasks: Mapped[list[ReviewTask]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="ReviewTask.id"
    )
    audit_logs: Mapped[list[AuditLog]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="AuditLog.id"
    )


class Activity(Base):
    """Business-level timeline of everything that happened to a lead."""

    __tablename__ = "activities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True, nullable=False)
    activity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    lead: Mapped[Lead] = relationship(back_populates="activities")


class Message(Base):
    """An outbound message generated by the system (simulated delivery)."""

    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True, nullable=False)
    channel: Mapped[str] = mapped_column(String(30), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), default="outbound", nullable=False)
    message_type: Mapped[str] = mapped_column(String(40), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # simulated_sent | failed | blocked
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    delivery_note: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    lead: Mapped[Lead] = relationship(back_populates="messages")


class ReviewTask(Base):
    """A human-review task created for sensitive, uncertain or injected leads."""

    __tablename__ = "review_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True, nullable=False)
    reason: Mapped[str] = mapped_column(String(80), nullable=False)
    priority: Mapped[str] = mapped_column(String(10), default="high", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    assigned_to: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lead: Mapped[Lead] = relationship(back_populates="review_tasks")


class AuditLog(Base):
    """Technical audit trail. Contact details are masked before storage."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str | None] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE"), index=True, nullable=True
    )
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    actor: Mapped[str] = mapped_column(String(30), default="system", nullable=False)
    details: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    lead: Mapped[Lead | None] = relationship(back_populates="audit_logs")


class WebhookEvent(Base):
    """Processed webhook events for idempotency (unique per source + event_id)."""

    __tablename__ = "webhook_events"
    __table_args__ = (
        UniqueConstraint("source", "event_id", name="uq_webhook_source_event"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    lead_id: Mapped[str | None] = mapped_column(String(40), index=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # created | duplicate | idempotent_replay
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class FailedEvent(Base):
    """Persistent error queue for delivery, LLM and processing failures."""

    __tablename__ = "failed_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    lead_id: Mapped[str | None] = mapped_column(String(40), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    # pending | resolved
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
