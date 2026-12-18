"""Unit tests for the lead status state machine."""

from __future__ import annotations

import pytest

from app.core.exceptions import InvalidTransitionError
from app.core.state_machine import (
    ALLOWED_TRANSITIONS,
    LeadStatus,
    apply_status,
    can_transition,
    is_terminal,
    parse_status,
)


class DummyLead:
    def __init__(self, status: LeadStatus | str) -> None:
        self.id = "lead_dummy"
        self.status = status.value if isinstance(status, LeadStatus) else status


class TestStatusValues:
    def test_status_strings_are_stable(self):
        assert LeadStatus.NEW.value == "New"
        assert LeadStatus.QUALIFYING.value == "Qualifying"
        assert LeadStatus.SCORED.value == "Scored"
        assert LeadStatus.FOLLOW_UP_SENT.value == "Follow-up Sent"
        assert LeadStatus.HANDED_OVER.value == "Handed Over"
        assert LeadStatus.CLOSED.value == "Closed"
        assert LeadStatus.OPTED_OUT.value == "Opted-out"


class TestAllowedTransitions:
    @pytest.mark.parametrize(
        ("current", "target"),
        [
            (LeadStatus.NEW, LeadStatus.QUALIFYING),
            (LeadStatus.NEW, LeadStatus.HANDED_OVER),
            (LeadStatus.NEW, LeadStatus.OPTED_OUT),
            (LeadStatus.NEW, LeadStatus.CLOSED),
            (LeadStatus.QUALIFYING, LeadStatus.SCORED),
            (LeadStatus.SCORED, LeadStatus.QUALIFYING),
            (LeadStatus.SCORED, LeadStatus.FOLLOW_UP_SENT),
            (LeadStatus.SCORED, LeadStatus.HANDED_OVER),
            (LeadStatus.FOLLOW_UP_SENT, LeadStatus.HANDED_OVER),
            (LeadStatus.FOLLOW_UP_SENT, LeadStatus.OPTED_OUT),
            (LeadStatus.HANDED_OVER, LeadStatus.CLOSED),
            (LeadStatus.HANDED_OVER, LeadStatus.OPTED_OUT),
            (LeadStatus.CLOSED, LeadStatus.OPTED_OUT),
        ],
    )
    def test_allowed(self, current, target):
        assert can_transition(current, target) is True

    @pytest.mark.parametrize(
        ("current", "target"),
        [
            (LeadStatus.NEW, LeadStatus.SCORED),
            (LeadStatus.NEW, LeadStatus.FOLLOW_UP_SENT),
            (LeadStatus.QUALIFYING, LeadStatus.FOLLOW_UP_SENT),
            (LeadStatus.SCORED, LeadStatus.NEW),
            (LeadStatus.FOLLOW_UP_SENT, LeadStatus.SCORED),
            (LeadStatus.FOLLOW_UP_SENT, LeadStatus.QUALIFYING),
            (LeadStatus.HANDED_OVER, LeadStatus.FOLLOW_UP_SENT),
            (LeadStatus.HANDED_OVER, LeadStatus.SCORED),
            (LeadStatus.CLOSED, LeadStatus.HANDED_OVER),
            (LeadStatus.CLOSED, LeadStatus.SCORED),
            (LeadStatus.OPTED_OUT, LeadStatus.NEW),
            (LeadStatus.OPTED_OUT, LeadStatus.QUALIFYING),
            (LeadStatus.OPTED_OUT, LeadStatus.SCORED),
            (LeadStatus.OPTED_OUT, LeadStatus.FOLLOW_UP_SENT),
            (LeadStatus.OPTED_OUT, LeadStatus.HANDED_OVER),
            (LeadStatus.OPTED_OUT, LeadStatus.CLOSED),
        ],
    )
    def test_disallowed(self, current, target):
        assert can_transition(current, target) is False

    def test_accepted_as_plain_strings(self):
        assert can_transition("New", "Qualifying") is True
        assert can_transition("Handed Over", "Follow-up Sent") is False


class TestApplyStatus:
    def test_valid_transition_updates_lead(self):
        lead = DummyLead(LeadStatus.NEW)
        apply_status(lead, LeadStatus.QUALIFYING)
        assert lead.status == "Qualifying"

    def test_invalid_transition_raises_and_leaves_lead_untouched(self):
        lead = DummyLead(LeadStatus.OPTED_OUT)
        with pytest.raises(InvalidTransitionError) as excinfo:
            apply_status(lead, LeadStatus.NEW)
        assert excinfo.value.status_code == 409
        assert excinfo.value.error_code == "invalid_status_transition"
        assert lead.status == "Opted-out"

    def test_parse_status_rejects_unknown_value(self):
        with pytest.raises(InvalidTransitionError):
            parse_status("Bogus")

    def test_parse_status_accepts_enum(self):
        assert parse_status(LeadStatus.SCORED) is LeadStatus.SCORED

    def test_is_terminal_only_for_opted_out(self):
        assert is_terminal(LeadStatus.OPTED_OUT) is True
        for status in ALLOWED_TRANSITIONS:
            if status is not LeadStatus.OPTED_OUT:
                assert is_terminal(status) is False
