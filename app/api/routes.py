"""HTTP API routes (the webhook + CRM layer).

Routes stay thin: they validate payloads, open a DB session, call the
workflow/services, and translate domain errors into consistent JSON error
responses (see ``app.main``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai.client import LLMClient, build_ai_client
from app.config import get_settings
from app.core.exceptions import DatabaseUnavailableError, LeadNotFoundError
from app.models.database import get_db
from app.models.lead import Lead
from app.schemas.lead import (
    FollowUpResponse,
    HandoverRequest,
    HealthResponse,
    HistoryResponse,
    InstagramWebhookPayload,
    IntakeResponse,
    LeadDetail,
    LeadListResponse,
    LeadSummary,
    OptOutRequest,
    WebsiteLeadPayload,
)
from app.services.audit import append_failed_event_fallback
from app.services.followup import send_follow_up
from app.services.normalizer import normalize_instagram_payload, normalize_website_payload
from app.services.workflow import (
    hand_over_lead,
    intake_lead,
    mark_lead_opted_out,
    requalify_lead,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# Dependencies and helpers
# ---------------------------------------------------------------------------
def get_ai_client() -> LLMClient:
    """Provide the configured LLM client.

    Tests and the evaluation harness override this dependency with
    ``app.dependency_overrides[get_ai_client]`` to inject a mock, a scripted
    client, or a different prompt variant.
    """
    return build_ai_client(get_settings())


@contextmanager
def db_error_guard(db: Session) -> Iterator[None]:
    """Convert unexpected database errors into a clean 503 response.

    The failure is also appended to the JSONL fallback error log so it is
    never silently lost, even when the database itself is down.
    """
    try:
        yield
    except SQLAlchemyError as exc:
        try:
            db.rollback()
        except Exception:  # pragma: no cover - rollback on a dead session
            pass
        append_failed_event_fallback("database_error", f"{type(exc).__name__}: {exc}")
        raise DatabaseUnavailableError(
            "The database is temporarily unavailable. Please retry shortly."
        ) from exc


def _get_lead_or_404(db: Session, lead_id: str) -> Lead:
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead '{lead_id}' was not found.")
    return lead


def _intake_response(result, response: Response) -> IntakeResponse:
    response.status_code = status.HTTP_200_OK if result.duplicate else status.HTTP_201_CREATED
    return IntakeResponse(
        lead=LeadDetail.model_validate(result.lead),
        duplicate=result.duplicate,
        idempotent_replay=result.idempotent_replay,
        message_sent=result.message_sent,
        routing_action=result.routing_action,
        detail=result.detail,
    )


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------
@router.get("/health", response_model=HealthResponse, tags=["system"])
def health_check(db: Session = Depends(get_db)) -> HealthResponse:
    settings = get_settings()
    try:
        db.execute(text("SELECT 1"))
        database = "ok"
        status_value = "ok"
    except SQLAlchemyError:
        database = "unavailable"
        status_value = "degraded"
    return HealthResponse(
        status=status_value,
        version=settings.app_version,
        environment=settings.app_env,
        database=database,
        llm_mode=settings.llm_mode,
        llm_model=settings.llm_model if settings.is_live_llm else "mock",
        prompt_version=settings.prompt_version,
    )


# ---------------------------------------------------------------------------
# Lead intake (webhooks)
# ---------------------------------------------------------------------------
@router.post(
    "/leads/instagram",
    response_model=IntakeResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["intake"],
    summary="Receive an Instagram DM / comment / lead-form event",
)
def receive_instagram_lead(
    payload: InstagramWebhookPayload,
    response: Response,
    db: Session = Depends(get_db),
    client: LLMClient = Depends(get_ai_client),
) -> IntakeResponse:
    normalized = normalize_instagram_payload(payload)
    with db_error_guard(db):
        result = intake_lead(db, normalized, client, get_settings())
        return _intake_response(result, response)


@router.post(
    "/leads/website",
    response_model=IntakeResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["intake"],
    summary="Receive a website enquiry form submission",
)
def receive_website_lead(
    payload: WebsiteLeadPayload,
    response: Response,
    db: Session = Depends(get_db),
    client: LLMClient = Depends(get_ai_client),
) -> IntakeResponse:
    normalized = normalize_website_payload(payload)
    with db_error_guard(db):
        result = intake_lead(db, normalized, client, get_settings())
        return _intake_response(result, response)


# ---------------------------------------------------------------------------
# CRM read endpoints
# ---------------------------------------------------------------------------
@router.get("/leads", response_model=LeadListResponse, tags=["leads"])
def list_leads(
    category: str | None = Query(default=None, description="Hot | Warm | Cold"),
    status_filter: str | None = Query(default=None, alias="status"),
    needs_review: bool | None = Query(default=None),
    source: str | None = Query(default=None, description="instagram | website"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> LeadListResponse:
    conditions = []
    if category:
        conditions.append(func.lower(Lead.category) == category.lower())
    if status_filter:
        conditions.append(func.lower(Lead.status) == status_filter.lower())
    if needs_review is not None:
        conditions.append(Lead.needs_human_review.is_(needs_review))
    if source:
        conditions.append(func.lower(Lead.source) == source.lower())

    with db_error_guard(db):
        total = db.scalar(select(func.count()).select_from(Lead).where(*conditions)) or 0
        rows = db.scalars(
            select(Lead)
            .where(*conditions)
            .order_by(Lead.created_at.desc(), Lead.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    return LeadListResponse(
        total=total,
        items=[LeadSummary.model_validate(lead) for lead in rows],
    )


@router.get("/leads/{lead_id}", response_model=LeadDetail, tags=["leads"])
def get_lead(lead_id: str, db: Session = Depends(get_db)) -> LeadDetail:
    with db_error_guard(db):
        lead = _get_lead_or_404(db, lead_id)
        return LeadDetail.model_validate(lead)


@router.get("/leads/{lead_id}/history", response_model=HistoryResponse, tags=["leads"])
def get_lead_history(lead_id: str, db: Session = Depends(get_db)) -> HistoryResponse:
    with db_error_guard(db):
        lead = _get_lead_or_404(db, lead_id)
        return HistoryResponse.model_validate(
            {
                "lead_id": lead.id,
                "activities": lead.activities,
                "audit_logs": lead.audit_logs,
                "messages": lead.messages,
            }
        )


# ---------------------------------------------------------------------------
# Manual actions
# ---------------------------------------------------------------------------
@router.post("/leads/{lead_id}/qualify", response_model=IntakeResponse, tags=["actions"])
def requalify(
    lead_id: str,
    db: Session = Depends(get_db),
    client: LLMClient = Depends(get_ai_client),
) -> IntakeResponse:
    with db_error_guard(db):
        lead = _get_lead_or_404(db, lead_id)
        result = requalify_lead(db, lead, client, get_settings())
        return IntakeResponse(
            lead=LeadDetail.model_validate(lead),
            duplicate=False,
            idempotent_replay=False,
            message_sent=result.message_sent,
            routing_action=result.routing_action,
            detail="Lead re-qualified via API.",
        )


@router.post("/leads/{lead_id}/follow-up", response_model=FollowUpResponse, tags=["actions"])
def trigger_follow_up(lead_id: str, db: Session = Depends(get_db)) -> FollowUpResponse:
    settings = get_settings()
    with db_error_guard(db):
        lead = _get_lead_or_404(db, lead_id)
        result = send_follow_up(db, lead, settings=settings, is_manual=True)
        db.commit()
        return result


@router.post("/leads/{lead_id}/opt-out", response_model=LeadDetail, tags=["actions"])
def opt_out_lead(
    lead_id: str,
    payload: OptOutRequest | None = None,
    db: Session = Depends(get_db),
) -> LeadDetail:
    with db_error_guard(db):
        lead = _get_lead_or_404(db, lead_id)
        mark_lead_opted_out(
            db,
            lead,
            reason=payload.reason if payload else None,
            channel=payload.channel if payload else None,
        )
        return LeadDetail.model_validate(lead)


@router.post("/leads/{lead_id}/handover", response_model=LeadDetail, tags=["actions"])
def handover_lead(
    lead_id: str,
    payload: HandoverRequest | None = None,
    db: Session = Depends(get_db),
) -> LeadDetail:
    with db_error_guard(db):
        lead = _get_lead_or_404(db, lead_id)
        hand_over_lead(
            db,
            lead,
            reason=payload.reason if payload else None,
            assigned_to=payload.assigned_to if payload else None,
            priority=payload.priority if payload else "high",
        )
        return LeadDetail.model_validate(lead)
