"""Lead status state machine.

The LLM never changes a lead's status. Every status change in the system goes
through :func:`apply_status`, which validates the transition against an
explicit allow-list. Illegal transitions raise ``InvalidTransitionError`` and
the API returns HTTP 409.
"""

from enum import Enum

from app.core.exceptions import InvalidTransitionError


class LeadStatus(str, Enum):
    NEW = "New"
    QUALIFYING = "Qualifying"
    SCORED = "Scored"
    FOLLOW_UP_SENT = "Follow-up Sent"
    HANDED_OVER = "Handed Over"
    CLOSED = "Closed"
    OPTED_OUT = "Opted-out"


# Allowed transitions from each status. Anything not listed here is rejected.
ALLOWED_TRANSITIONS: dict[LeadStatus, set[LeadStatus]] = {
    LeadStatus.NEW: {
        LeadStatus.QUALIFYING,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.QUALIFYING: {
        LeadStatus.SCORED,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.SCORED: {
        LeadStatus.QUALIFYING,  # re-qualification via POST /leads/{id}/qualify
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.FOLLOW_UP_SENT: {
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.HANDED_OVER: {
        LeadStatus.CLOSED,
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.CLOSED: {
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.OPTED_OUT: set(),
}

# Human-readable description of each status, used in docs and the dashboard.
STATUS_DESCRIPTIONS: dict[LeadStatus, str] = {
    LeadStatus.NEW: "Lead captured and stored, qualification not started yet.",
    LeadStatus.QUALIFYING: "AI qualification is in progress.",
    LeadStatus.SCORED: "Qualification finished and a deterministic score was assigned.",
    LeadStatus.FOLLOW_UP_SENT: "At least one automated (simulated) message was delivered.",
    LeadStatus.HANDED_OVER: "A human owns the lead; automation is paused.",
    LeadStatus.CLOSED: "Work on the lead is finished.",
    LeadStatus.OPTED_OUT: "The lead asked not to be contacted; no automated messages allowed.",
}


def parse_status(value: str | LeadStatus) -> LeadStatus:
    if isinstance(value, LeadStatus):
        return value
    try:
        return LeadStatus(value)
    except ValueError as exc:
        raise InvalidTransitionError(f"Unknown lead status: {value!r}") from exc


def can_transition(current_status: str | LeadStatus, target_status: str | LeadStatus) -> bool:
    """Return True when moving from ``current_status`` to ``target_status`` is allowed."""
    current = parse_status(current_status)
    target = parse_status(target_status)
    return target in ALLOWED_TRANSITIONS[current]


def apply_status(lead, target_status: LeadStatus) -> LeadStatus:
    """Validate and apply a status change on a Lead model instance.

    Returns the new status. Raises ``InvalidTransitionError`` when the change
    is not allowed, leaving the lead untouched.
    """
    current = parse_status(lead.status)
    if target_status not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransitionError(
            f"Cannot move lead {lead.id} from '{current.value}' to '{target_status.value}'."
        )
    lead.status = target_status.value
    return target_status


def is_terminal(status: str | LeadStatus) -> bool:
    """True when no further status transitions are possible (opted-out)."""
    return len(ALLOWED_TRANSITIONS[parse_status(status)]) == 0
