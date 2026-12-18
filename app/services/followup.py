"""Follow-up generation, simulated delivery and message limits.

Messages are generated from deterministic, auditable templates. They never
invent prices, promises or meeting slots: Hot leads are invited to share
their own availability and a human confirms the slot.

Every message is stored in the ``messages`` table. Delivery is simulated; a
failed delivery is recorded with status ``failed``, added to the error queue
and does NOT move the lead to "Follow-up Sent".
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.ai.heuristics import phone_match_key
from app.config import Settings
from app.core.exceptions import (
    AutomationBlockedError,
    MessageLimitError,
    OptOutViolationError,
)
from app.core.security import mask_email, mask_phone
from app.core.state_machine import LeadStatus, apply_status
from app.models.lead import Lead, Message
from app.schemas.lead import FollowUpResponse, MessageResponse
from app.schemas.qualification import ServiceType
from app.services.audit import record_activity, record_audit, record_failed_event
from app.services.routing import RoutingAction
from app.services.scoring import SERVICE_LABELS

HOT_ACTIONS = {RoutingAction.HOT_CONSULTATION}
WARM_ACTIONS = {RoutingAction.WARM_FOLLOWUP}


@dataclass
class GeneratedMessage:
    channel: str
    message_type: str
    body: str


@dataclass
class DeliveryResult:
    success: bool
    note: str


def _first_name(customer_name: str | None) -> str:
    if not customer_name or not customer_name.strip():
        return "there"
    return customer_name.strip().split()[0]


def _service_phrase(lead: Lead) -> str:
    try:
        service = ServiceType(lead.service_required or "unknown")
    except ValueError:
        service = ServiceType.UNKNOWN
    if service == ServiceType.UNKNOWN:
        return "your requirements"
    return SERVICE_LABELS.get(service, "your requirements")


def _context_sentences(lead: Lead) -> str:
    """Personalised facts only - every sentence is grounded in stored data."""
    sentences: list[str] = []
    if lead.company_name:
        sentences.append(f"We have noted the enquiry for {lead.company_name}.")
    if lead.budget:
        sentences.append(f"Thanks for sharing a budget range of {lead.budget}.")
    if lead.timeline:
        sentences.append(f"We have noted your timeline: {lead.timeline}.")
    return (" " + " ".join(sentences)) if sentences else ""


def _questions_block(questions: list[str]) -> str:
    if not questions:
        return ""
    lines = "\n".join(f"{index}. {question}" for index, question in enumerate(questions[:2], start=1))
    return f"\n\nTo help us move forward, could you share:\n{lines}"


def _build_hot_message(lead: Lead) -> str:
    greeting = f"Hi {_first_name(lead.customer_name)},"
    context = _context_sentences(lead)
    questions = _questions_block(lead.clarifying_questions or [])
    return (
        f"{greeting} thank you for reaching out to us about {_service_phrase(lead)}.{context}\n\n"
        "Based on what you have shared, a short consultation with our team would be the best next step. "
        "Please reply with a couple of time windows that suit you, and a member of our team will confirm the exact slot.\n"
        f"{questions}\n\n"
        "Best regards,\nPrewise Team"
    )


def _build_warm_message(lead: Lead) -> str:
    greeting = f"Hi {_first_name(lead.customer_name)},"
    context = _context_sentences(lead)
    questions = _questions_block(lead.clarifying_questions or [])
    if questions:
        closing = (
            f"{questions}\n\n"
            "If you would prefer to talk it through, just reply with a time that suits you and we will confirm a short call.\n\n"
        )
    else:
        closing = (
            "\n\nWould you like us to prepare a short outline of how we would approach this? "
            "Just reply to this message and we will take it from there. If a quick call is easier, share a time that works for you.\n\n"
        )
    return (
        f"{greeting} thank you for your enquiry about {_service_phrase(lead)}.{context}\n\n"
        "We would be glad to help."
        f"{closing}"
        "Best regards,\nPrewise Team"
    )


def _build_cold_message(lead: Lead) -> str:
    greeting = f"Hi {_first_name(lead.customer_name)},"
    service_line = ""
    if lead.service_required and lead.service_required != ServiceType.UNKNOWN.value:
        service_line = f" We have noted your interest in {_service_phrase(lead)}."
    questions = _questions_block(lead.clarifying_questions or [])
    if questions:
        closing = f"{questions}\n\nThere is no pressure at all - whenever you are ready, just reply to this message and we will be happy to help.\n\n"
    else:
        closing = "\n\nThere is no pressure at all - whenever you are ready, just reply to this message and we will be happy to help.\n\n"
    return f"{greeting} thanks for getting in touch with us.{service_line}{closing}Best regards,\nPrewise Team"


def generate_follow_up_message(lead: Lead, action: RoutingAction) -> GeneratedMessage:
    """Build the simulated outbound message for a routing action."""
    channel = choose_channel(lead)
    if action in HOT_ACTIONS:
        return GeneratedMessage(channel=channel, message_type="consultation_invite", body=_build_hot_message(lead))
    if action in WARM_ACTIONS:
        return GeneratedMessage(channel=channel, message_type="follow_up", body=_build_warm_message(lead))
    return GeneratedMessage(channel=channel, message_type="nurture", body=_build_cold_message(lead))


def choose_channel(lead: Lead) -> str:
    """Pick the simulated delivery channel from preference, then availability."""
    preference = (lead.contact_preference or "unknown").lower()
    if preference == "email" and lead.email:
        return "email"
    if preference == "whatsapp" and lead.phone:
        return "whatsapp"
    if preference == "phone" and lead.phone:
        return "sms"
    if preference == "instagram_dm" and (lead.sender_handle or lead.external_lead_id):
        return "instagram_dm"
    if lead.email:
        return "email"
    if lead.phone:
        return "sms"
    if lead.source == "instagram" and (lead.sender_handle or lead.external_lead_id):
        return "instagram_dm"
    return "instagram_dm"


def simulate_delivery(lead: Lead, channel: str, settings: Settings) -> DeliveryResult:
    """Simulate message delivery. Deterministic failure hooks make it testable."""
    recipient = ""
    if channel == "email":
        recipient = lead.email or ""
    elif channel in {"sms", "whatsapp"}:
        recipient = lead.phone or ""
    else:
        recipient = lead.sender_handle or lead.external_lead_id or ""

    if settings.simulate_delivery_failure:
        return DeliveryResult(False, "Simulated delivery failure (SIMULATE_DELIVERY_FAILURE=true).")

    if channel == "email" and lead.email:
        lowered = lead.email.lower()
        if any(tag in lowered for tag in ("bounce", "invalid", "deliveryfail")):
            return DeliveryResult(False, f"Simulated delivery failure: mailbox unavailable ({mask_email(lead.email)}).")
    if channel in {"sms", "whatsapp"} and lead.phone:
        key = phone_match_key(lead.phone)
        if key and key.endswith("0000"):
            return DeliveryResult(False, f"Simulated delivery failure: number unreachable ({mask_phone(lead.phone)}).")

    if not recipient:
        return DeliveryResult(False, f"Simulated delivery failure: no recipient address for channel '{channel}'.")

    return DeliveryResult(True, f"Simulated delivery succeeded via {channel} (no real message was sent).")


def _resolve_action(lead: Lead) -> RoutingAction:
    try:
        if lead.routing_action:
            action = RoutingAction(lead.routing_action)
            if action in {RoutingAction.HOT_CONSULTATION, RoutingAction.WARM_FOLLOWUP, RoutingAction.COLD_NURTURE}:
                return action
    except ValueError:
        pass
    if lead.category == "Hot":
        return RoutingAction.HOT_CONSULTATION
    if lead.category == "Warm":
        return RoutingAction.WARM_FOLLOWUP
    if lead.category == "Cold":
        return RoutingAction.COLD_NURTURE
    raise AutomationBlockedError("Lead has not been qualified and scored yet.")


def ensure_automation_allowed(lead: Lead, settings: Settings) -> None:
    """Raise an ``AppError`` if an automated message must not be sent."""
    if lead.status == LeadStatus.OPTED_OUT.value or lead.is_opt_out:
        raise OptOutViolationError("Lead has opted out. Automated messages are permanently blocked.")
    if lead.is_sensitive or lead.routing_action == RoutingAction.HANDOVER_SENSITIVE.value:
        raise AutomationBlockedError("Sensitive lead: a human must respond. Automated sales messages are blocked.")
    if lead.status == LeadStatus.HANDED_OVER.value:
        raise AutomationBlockedError("Lead is handed over to a human. Automation is paused.")
    if lead.status == LeadStatus.CLOSED.value:
        raise AutomationBlockedError("Lead is closed.")
    if lead.status in {LeadStatus.NEW.value, LeadStatus.QUALIFYING.value}:
        raise AutomationBlockedError("Lead must be qualified and scored before a follow-up can be sent.")
    if lead.routing_action == RoutingAction.COLD_PARK.value:
        raise AutomationBlockedError("Lead is parked (non-sales intent). Automated outreach is disabled.")
    if lead.needs_human_review:
        raise AutomationBlockedError("Lead requires human review. Automation is paused.")
    if lead.message_count >= settings.max_messages_per_lead:
        raise MessageLimitError(
            f"Message limit reached for this lead ({lead.message_count}/{settings.max_messages_per_lead})."
        )


def send_follow_up(db: Session, lead: Lead, *, settings: Settings, is_manual: bool = False) -> FollowUpResponse:
    """Generate, simulate delivery, and record a follow-up message.

    The caller is responsible for committing the session.
    """
    ensure_automation_allowed(lead, settings)
    action = _resolve_action(lead)
    generated = generate_follow_up_message(lead, action)
    delivery = simulate_delivery(lead, generated.channel, settings)
    actor = "api" if is_manual else "system"

    message = Message(
        lead_id=lead.id,
        channel=generated.channel,
        direction="outbound",
        message_type=generated.message_type,
        body=generated.body,
        status="simulated_sent" if delivery.success else "failed",
        delivery_note=delivery.note,
    )
    db.add(message)
    db.flush()

    if delivery.success:
        lead.message_count += 1
        if lead.status == LeadStatus.SCORED.value:
            apply_status(lead, LeadStatus.FOLLOW_UP_SENT)
        record_activity(
            db,
            lead.id,
            "follow_up_sent",
            f"{generated.message_type} sent via {generated.channel} (simulated).",
            {"message_id": message.id, "channel": generated.channel, "message_type": generated.message_type},
        )
        record_audit(
            db,
            "follow_up_sent",
            lead_id=lead.id,
            actor=actor,
            details={"message_id": message.id, "channel": generated.channel, "message_type": generated.message_type},
        )
        return FollowUpResponse(
            lead_id=lead.id,
            sent=True,
            message=MessageResponse.model_validate(message),
            lead_status=lead.status,
        )

    record_activity(
        db,
        lead.id,
        "delivery_failed",
        "Simulated delivery failed. The message was logged and added to the error queue.",
        {"message_id": message.id, "channel": generated.channel, "note": delivery.note},
    )
    record_audit(
        db,
        "delivery_failed",
        lead_id=lead.id,
        actor=actor,
        details={"message_id": message.id, "channel": generated.channel, "note": delivery.note},
    )
    record_failed_event(
        db,
        "message_delivery_failed",
        delivery.note,
        lead_id=lead.id,
        payload={"message_id": message.id, "channel": generated.channel, "message_type": generated.message_type},
    )
    return FollowUpResponse(
        lead_id=lead.id,
        sent=False,
        reason="delivery_failed",
        message=MessageResponse.model_validate(message),
        lead_status=lead.status,
    )
