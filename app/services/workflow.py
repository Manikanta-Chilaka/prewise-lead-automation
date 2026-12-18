"""End-to-end lead workflow (orchestration layer).

    Lead Source -> API Endpoint -> Normalise -> Idempotency check
    -> Duplicate detection -> Store lead (New) -> AI qualification
    -> Validation -> Deterministic scoring -> CRM update (Scored)
    -> Routing decision -> Follow-up / Human handover / Opt-out / Park
    -> Activity + audit logging

Routes and the evaluation harness both call :func:`intake_lead`, so the
evaluated workflow is exactly the production workflow.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.client import LLMClient
from app.config import Settings
from app.core.exceptions import (
    AutomationBlockedError,
    InvalidTransitionError,
    OptOutViolationError,
)
from app.core.security import check_text_guardrails
from app.core.state_machine import LeadStatus, apply_status
from app.models.lead import Lead, ReviewTask, WebhookEvent, utcnow
from app.schemas.lead import NormalizedLead
from app.schemas.qualification import ContactPreference, Intent
from app.services import deduplication
from app.services.audit import record_activity, record_audit, record_failed_event
from app.services.followup import send_follow_up
from app.services.qualification import QualificationOutcome, run_qualification
from app.services.routing import RoutingAction, RoutingDecision, decide_routing
from app.services.scoring import ScoreResult, ScoringConfig, score_lead


def new_lead_id() -> str:
    return "lead_" + uuid4().hex[:12]


@dataclass
class ProcessResult:
    message_sent: bool = False
    routing_action: str | None = None


@dataclass
class IntakeResult:
    lead: Lead
    duplicate: bool = False
    idempotent_replay: bool = False
    message_sent: bool = False
    routing_action: str | None = None
    detail: str | None = None


def _scoring_config(settings: Settings) -> ScoringConfig:
    return ScoringConfig(hot_threshold=settings.hot_threshold, warm_threshold=settings.warm_threshold)


def build_normalized_from_lead(lead: Lead) -> NormalizedLead:
    """Reconstruct a ``NormalizedLead`` from a stored lead (used by /qualify)."""
    try:
        preference = ContactPreference(lead.contact_preference)
    except ValueError:
        preference = ContactPreference.UNKNOWN
    return NormalizedLead(
        source=lead.source,
        event_id=f"manual-requalify-{lead.id}",
        external_lead_id=lead.external_lead_id,
        sender_handle=lead.sender_handle,
        customer_name=lead.customer_name,
        email=lead.email,
        phone=lead.phone,
        company_name=lead.company_name,
        message=lead.original_message,
        contact_preference=preference,
    )


# ---------------------------------------------------------------------------
# Intake
# ---------------------------------------------------------------------------
def intake_lead(
    db: Session,
    normalized: NormalizedLead,
    client: LLMClient,
    settings: Settings,
) -> IntakeResult:
    """Run the full intake workflow for one normalised lead and commit."""
    # 1. Idempotency: has this exact webhook event been processed before?
    processed_event = deduplication.find_processed_event(db, normalized.source, normalized.event_id)
    if processed_event is not None and processed_event.lead_id:
        existing = db.get(Lead, processed_event.lead_id)
        if existing is not None:
            record_activity(
                db,
                existing.id,
                "idempotent_replay",
                "Repeated webhook event ignored (idempotent replay). No new lead or message created.",
                {"event_id": normalized.event_id, "source": normalized.source},
            )
            record_audit(
                db,
                "idempotent_replay",
                lead_id=existing.id,
                actor="api",
                details={"event_id": normalized.event_id, "source": normalized.source},
            )
            db.commit()
            return IntakeResult(
                lead=existing,
                duplicate=True,
                idempotent_replay=True,
                routing_action=existing.routing_action,
                detail="Repeated webhook event; returned the existing lead without re-running automation.",
            )

    # 2. Duplicate detection across leads/sources.
    duplicate_match = deduplication.find_duplicate_lead(db, normalized)
    if duplicate_match is not None:
        existing = duplicate_match.lead
        db.add(
            WebhookEvent(
                source=normalized.source,
                event_id=normalized.event_id,
                lead_id=existing.id,
                payload_hash=normalized.payload_hash,
                outcome="duplicate",
            )
        )
        record_activity(
            db,
            existing.id,
            "duplicate_detected",
            f"Duplicate submission detected ({duplicate_match.reason}). No new lead or message created.",
            {
                "event_id": normalized.event_id,
                "source": normalized.source,
                "match_reason": duplicate_match.reason,
            },
        )
        record_audit(
            db,
            "duplicate_detected",
            lead_id=existing.id,
            actor="api",
            details={
                "match_reason": duplicate_match.reason,
                "event_id": normalized.event_id,
                "source": normalized.source,
            },
        )
        db.commit()
        return IntakeResult(
            lead=existing,
            duplicate=True,
            idempotent_replay=False,
            routing_action=existing.routing_action,
            detail=f"Duplicate of existing lead ({duplicate_match.reason}); no new lead or message created.",
        )

    # 3. Create the lead in status New.
    lead = Lead(
        id=new_lead_id(),
        source=normalized.source,
        external_lead_id=normalized.external_lead_id,
        sender_handle=normalized.sender_handle,
        customer_name=normalized.customer_name,
        email=normalized.email,
        phone=normalized.phone,
        company_name=normalized.company_name,
        original_message=normalized.message,
        contact_preference=normalized.contact_preference.value,
        status=LeadStatus.NEW.value,
        owner="unassigned",
    )
    db.add(lead)
    db.add(
        WebhookEvent(
            source=normalized.source,
            event_id=normalized.event_id,
            lead_id=lead.id,
            payload_hash=normalized.payload_hash,
            outcome="created",
        )
    )
    try:
        db.flush()
    except IntegrityError:
        # Concurrent delivery of the same event: the unique constraint fired.
        db.rollback()
        processed_event = deduplication.find_processed_event(db, normalized.source, normalized.event_id)
        if processed_event is not None and processed_event.lead_id:
            existing = db.get(Lead, processed_event.lead_id)
            if existing is not None:
                return IntakeResult(
                    lead=existing,
                    duplicate=True,
                    idempotent_replay=True,
                    routing_action=existing.routing_action,
                    detail="Repeated webhook event; returned the existing lead without re-running automation.",
                )
        raise

    record_activity(
        db,
        lead.id,
        "lead_captured",
        f"Lead captured from {normalized.source}.",
        {"event_id": normalized.event_id, "source": normalized.source},
    )
    record_audit(
        db,
        "lead_captured",
        lead_id=lead.id,
        actor="api",
        details={"source": normalized.source, "event_id": normalized.event_id},
    )

    # 4. Qualify, score, route and act.
    process_result = process_lead(db, lead, normalized=normalized, client=client, settings=settings)
    db.commit()
    return IntakeResult(
        lead=lead,
        duplicate=False,
        idempotent_replay=False,
        message_sent=process_result.message_sent,
        routing_action=process_result.routing_action,
    )


# ---------------------------------------------------------------------------
# Qualification -> scoring -> routing
# ---------------------------------------------------------------------------
def process_lead(
    db: Session,
    lead: Lead,
    *,
    normalized: NormalizedLead,
    client: LLMClient,
    settings: Settings,
) -> ProcessResult:
    """Qualify, score and route an existing lead. Does not commit."""
    # Deterministic opt-out short-circuit: no LLM call, no message.
    guardrails = check_text_guardrails(lead.original_message)
    if guardrails.is_opt_out:
        if lead.status in {LeadStatus.NEW.value, LeadStatus.SCORED.value}:
            apply_status(lead, LeadStatus.OPTED_OUT)
        lead.is_opt_out = True
        lead.intent = Intent.OPT_OUT.value
        lead.routing_action = RoutingAction.OPT_OUT.value
        lead.needs_human_review = False
        lead.confidence = 1.0
        lead.missing_critical_info = []
        lead.clarifying_questions = []
        record_activity(
            db,
            lead.id,
            "opt_out",
            "Customer asked not to be contacted. Automation suppressed by deterministic guardrail.",
            {"event_id": normalized.event_id},
        )
        record_audit(
            db,
            "opt_out",
            lead_id=lead.id,
            actor="system",
            details={"source": "deterministic_guardrail", "event_id": normalized.event_id},
        )
        return ProcessResult(message_sent=False, routing_action=lead.routing_action)

    if lead.status in {LeadStatus.NEW.value, LeadStatus.SCORED.value}:
        apply_status(lead, LeadStatus.QUALIFYING)

    outcome = run_qualification(normalized, client, settings)
    _apply_qualification_to_lead(lead, outcome)

    if outcome.extraction.used_fallback:
        record_activity(
            db,
            lead.id,
            "qualification_fallback",
            "AI qualification failed; safe fallback used and the lead is routed to human review.",
            {"error": outcome.extraction.error, "attempts": outcome.extraction.attempts},
        )
        record_audit(
            db,
            "llm_fallback_used",
            lead_id=lead.id,
            actor="system",
            details={
                "error": outcome.extraction.error or "",
                "prompt_version": outcome.extraction.prompt_version,
                "model": outcome.extraction.model,
                "attempts": outcome.extraction.attempts,
            },
        )
        record_failed_event(
            db,
            "llm_extraction_failed",
            outcome.extraction.error or "LLM extraction failed",
            lead_id=lead.id,
            payload={
                "prompt_version": outcome.extraction.prompt_version,
                "model": outcome.extraction.model,
                "attempts": outcome.extraction.attempts,
                "repair_attempted": outcome.extraction.repair_attempted,
            },
        )
    else:
        record_activity(
            db,
            lead.id,
            "qualification_completed",
            f"AI qualification completed ({outcome.extraction.model}, prompt {outcome.extraction.prompt_version}).",
            {
                "service_required": lead.service_required,
                "intent": lead.intent,
                "confidence": lead.confidence,
                "prompt_version": outcome.extraction.prompt_version,
                "model": outcome.extraction.model,
                "attempts": outcome.extraction.attempts,
                "repair_attempted": outcome.extraction.repair_attempted,
            },
        )
        record_audit(
            db,
            "qualification_completed",
            lead_id=lead.id,
            actor="system",
            details={
                "prompt_version": outcome.extraction.prompt_version,
                "model": outcome.extraction.model,
                "confidence": lead.confidence,
            },
        )

    score_result = score_lead(
        outcome.result,
        lead.original_message,
        guardrails=outcome.guardrails,
        config=_scoring_config(settings),
    )
    _apply_score_to_lead(lead, score_result)
    apply_status(lead, LeadStatus.SCORED)
    record_activity(
        db,
        lead.id,
        "scored",
        score_result.reason,
        {
            "score": score_result.score,
            "category": score_result.category.value,
            "confidence": score_result.confidence,
            "breakdown": score_result.breakdown,
        },
    )
    record_audit(
        db,
        "scored",
        lead_id=lead.id,
        actor="system",
        details={"score": score_result.score, "category": score_result.category.value},
    )

    decision = decide_routing(
        qualification=outcome.result,
        score=score_result,
        guardrails=outcome.guardrails,
        extraction_fallback_used=outcome.extraction.used_fallback,
        settings=settings,
    )
    lead.routing_action = decision.action.value
    lead.needs_human_review = decision.needs_human_review
    record_activity(
        db,
        lead.id,
        "routing_decided",
        decision.detail,
        {"routing_action": decision.action.value, "needs_human_review": decision.needs_human_review},
    )
    record_audit(
        db,
        "routing_decided",
        lead_id=lead.id,
        actor="system",
        details={"routing_action": decision.action.value, "needs_human_review": decision.needs_human_review},
    )

    return _execute_routing_action(db, lead, decision, settings)


def _apply_qualification_to_lead(lead: Lead, outcome: QualificationOutcome) -> None:
    result = outcome.result
    lead.customer_name = result.customer_name or lead.customer_name
    lead.email = result.email or lead.email
    lead.phone = result.phone or lead.phone
    lead.company_name = result.company_name or lead.company_name
    lead.company_location = result.company_location
    lead.business_requirement = result.business_requirement
    lead.service_required = result.service_required.value
    lead.budget = result.budget
    lead.budget_band = result.budget_band.value
    lead.timeline = result.timeline
    lead.timeline_band = result.timeline_band.value
    lead.decision_authority = result.decision_authority.value
    lead.contact_preference = result.contact_preference.value
    lead.intent = result.intent.value
    lead.missing_critical_info = outcome.missing_critical_info
    lead.clarifying_questions = outcome.clarifying_questions
    lead.is_sensitive = result.is_sensitive
    lead.sensitivity_type = result.sensitivity_type
    lead.is_opt_out = result.is_opt_out
    lead.is_spam = result.is_spam or result.intent == Intent.SPAM
    lead.prompt_injection_detected = result.prompt_injection_detected
    lead.confidence = result.confidence
    lead.prompt_version = outcome.extraction.prompt_version
    lead.llm_model = outcome.extraction.model
    lead.extraction_fallback_used = outcome.extraction.used_fallback


def _apply_score_to_lead(lead: Lead, score_result: ScoreResult) -> None:
    lead.score = score_result.score
    lead.category = score_result.category.value
    lead.score_reason = score_result.reason
    lead.confidence = score_result.confidence
    lead.positive_signals = score_result.positive_signals
    lead.negative_signals = score_result.negative_signals
    lead.score_breakdown = score_result.breakdown


def _execute_routing_action(
    db: Session,
    lead: Lead,
    decision: RoutingDecision,
    settings: Settings,
) -> ProcessResult:
    if decision.action == RoutingAction.OPT_OUT:
        if lead.status != LeadStatus.OPTED_OUT.value:
            apply_status(lead, LeadStatus.OPTED_OUT)
        lead.is_opt_out = True
        lead.intent = Intent.OPT_OUT.value
        record_activity(
            db,
            lead.id,
            "opt_out",
            "Customer asked not to be contacted (detected by AI). Automation suppressed.",
            {"routing_action": decision.action.value},
        )
        record_audit(db, "opt_out", lead_id=lead.id, actor="system", details={"source": "ai_flag"})
        return ProcessResult(message_sent=False, routing_action=lead.routing_action)

    if decision.needs_human_review:
        apply_status(lead, LeadStatus.HANDED_OVER)
        lead.owner = decision.owner or "human_review_queue"
        task = ReviewTask(
            lead=lead,
            reason=decision.review_reason or "manual_review",
            priority=decision.review_priority or "medium",
            status="open",
            assigned_to=None,
        )
        db.add(task)
        db.flush()
        record_activity(
            db,
            lead.id,
            "review_task_created",
            f"Human review task created: {task.reason} (priority {task.priority}).",
            {"review_task_id": task.id, "reason": task.reason, "priority": task.priority},
        )
        record_activity(
            db,
            lead.id,
            "handed_over",
            f"Lead handed over to {lead.owner}. No automated sales message sent.",
            {"owner": lead.owner, "routing_action": decision.action.value},
        )
        record_audit(
            db,
            "handover",
            lead_id=lead.id,
            actor="system",
            details={"owner": lead.owner, "reason": task.reason, "routing_action": decision.action.value},
        )
        return ProcessResult(message_sent=False, routing_action=lead.routing_action)

    if decision.action == RoutingAction.COLD_PARK:
        record_activity(
            db,
            lead.id,
            "parked",
            decision.detail,
            {"routing_action": decision.action.value},
        )
        record_audit(
            db,
            "lead_parked",
            lead_id=lead.id,
            actor="system",
            details={"routing_action": decision.action.value},
        )
        return ProcessResult(message_sent=False, routing_action=lead.routing_action)

    # Hot / Warm / Cold nurture: generate and simulate a follow-up message.
    follow_up = send_follow_up(db, lead, settings=settings)
    return ProcessResult(message_sent=follow_up.sent, routing_action=lead.routing_action)


# ---------------------------------------------------------------------------
# Manual actions
# ---------------------------------------------------------------------------
def requalify_lead(db: Session, lead: Lead, client: LLMClient, settings: Settings) -> ProcessResult:
    """Re-run AI qualification, scoring and routing for an existing lead."""
    if lead.status == LeadStatus.OPTED_OUT.value or lead.is_opt_out:
        raise OptOutViolationError("Lead has opted out and cannot be re-qualified.")
    if lead.status not in {LeadStatus.NEW.value, LeadStatus.QUALIFYING.value, LeadStatus.SCORED.value}:
        raise AutomationBlockedError(
            f"Lead in status '{lead.status}' cannot be re-qualified. "
            "Only leads in New, Qualifying or Scored status can be re-processed."
        )
    normalized = build_normalized_from_lead(lead)
    record_activity(db, lead.id, "requalification_requested", "Manual re-qualification requested via API.", {})
    record_audit(db, "requalification_requested", lead_id=lead.id, actor="api", details={})
    result = process_lead(db, lead, normalized=normalized, client=client, settings=settings)
    db.commit()
    return result


def mark_lead_opted_out(
    db: Session,
    lead: Lead,
    *,
    reason: str | None = None,
    channel: str | None = None,
) -> Lead:
    """Enforce an opt-out requested through the API or by a human agent."""
    if lead.status == LeadStatus.OPTED_OUT.value:
        record_audit(
            db,
            "opt_out",
            lead_id=lead.id,
            actor="api",
            details={"note": "already opted out", "reason": reason or "", "channel": channel or ""},
        )
        db.commit()
        return lead

    if lead.status == LeadStatus.CLOSED.value:
        # Closed -> Opted-out is the one allowed exit from Closed.
        apply_status(lead, LeadStatus.OPTED_OUT)
    else:
        apply_status(lead, LeadStatus.OPTED_OUT)

    lead.is_opt_out = True
    lead.intent = Intent.OPT_OUT.value
    lead.needs_human_review = False
    lead.routing_action = RoutingAction.OPT_OUT.value
    record_activity(
        db,
        lead.id,
        "opt_out",
        "Lead opted out. All future automated messages are permanently blocked.",
        {"reason": reason, "channel": channel},
    )
    record_audit(
        db,
        "opt_out",
        lead_id=lead.id,
        actor="api",
        details={"reason": reason or "", "channel": channel or ""},
    )
    db.commit()
    return lead


def hand_over_lead(
    db: Session,
    lead: Lead,
    *,
    reason: str | None = None,
    assigned_to: str | None = None,
    priority: str = "high",
) -> Lead:
    """Manually hand a lead over to a human owner."""
    if lead.status == LeadStatus.OPTED_OUT.value:
        raise OptOutViolationError("An opted-out lead cannot be handed over for outreach.")
    if lead.status == LeadStatus.CLOSED.value:
        raise InvalidTransitionError("A closed lead cannot be handed over.")
    if lead.status == LeadStatus.HANDED_OVER.value:
        raise InvalidTransitionError("Lead is already handed over.")

    apply_status(lead, LeadStatus.HANDED_OVER)
    lead.owner = assigned_to or "human_sales"
    lead.needs_human_review = True

    open_task = next((task for task in lead.review_tasks if task.status == "open"), None)
    if open_task is None:
        task = ReviewTask(
            lead=lead,
            reason=reason or "manual_handover",
            priority=priority,
            status="open",
            assigned_to=assigned_to,
        )
        db.add(task)
        db.flush()
    else:
        open_task.assigned_to = assigned_to or open_task.assigned_to

    record_activity(
        db,
        lead.id,
        "handed_over",
        f"Lead manually handed over to {lead.owner}.",
        {"owner": lead.owner, "reason": reason or "manual_handover"},
    )
    record_audit(
        db,
        "handover",
        lead_id=lead.id,
        actor="api",
        details={"owner": lead.owner, "reason": reason or "manual_handover", "manual": True},
    )
    db.commit()
    return lead
