"""Unit tests for payload normalisation and the shared parsers."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.core.exceptions import NormalizationError
from app.schemas.lead import InstagramWebhookPayload, WebsiteLeadPayload
from app.schemas.qualification import ContactPreference
from app.services.normalizer import (
    message_fingerprint,
    normalize_instagram_payload,
    normalize_website_payload,
    parse_contact_preference,
    parse_timestamp,
    payload_hash,
)


class TestMessageFingerprint:
    def test_ignores_case_and_punctuation(self):
        assert message_fingerprint("Need a website! ASAP.") == message_fingerprint("need a website asap")

    def test_different_messages_differ(self):
        assert message_fingerprint("Need a website") != message_fingerprint("Need a mobile app")

    def test_payload_hash_is_stable_and_sensitive(self):
        assert payload_hash({"a": 1, "b": 2}) == payload_hash({"b": 2, "a": 1})
        assert payload_hash({"a": 1}) != payload_hash({"a": 2})


class TestParseTimestamp:
    def test_none_returns_none(self):
        assert parse_timestamp(None) is None

    def test_unix_seconds(self):
        parsed = parse_timestamp(1_700_000_000)
        assert parsed == datetime.fromtimestamp(1_700_000_000, tz=timezone.utc)

    def test_unix_milliseconds(self):
        assert parse_timestamp(1_700_000_000_000) == parse_timestamp(1_700_000_000)

    def test_digit_string(self):
        assert parse_timestamp("1700000000") == parse_timestamp(1_700_000_000)

    def test_iso_with_z(self):
        parsed = parse_timestamp("2026-01-02T03:04:05Z")
        assert parsed == datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

    def test_iso_without_timezone_gets_utc(self):
        parsed = parse_timestamp("2026-01-02T03:04:05")
        assert parsed is not None and parsed.tzinfo == timezone.utc

    def test_invalid_string_returns_none(self):
        assert parse_timestamp("not a date") is None


class TestParseContactPreference:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("whatsapp", ContactPreference.WHATSAPP),
            ("WhatsApp", ContactPreference.WHATSAPP),
            ("phone call", ContactPreference.PHONE),
            ("Call", ContactPreference.PHONE),
            ("sms", ContactPreference.PHONE),
            ("e-mail", ContactPreference.EMAIL),
            ("email", ContactPreference.EMAIL),
            ("insta", ContactPreference.INSTAGRAM_DM),
            ("dm", ContactPreference.INSTAGRAM_DM),
            ("carrier pigeon", ContactPreference.UNKNOWN),
            (None, ContactPreference.UNKNOWN),
            ("", ContactPreference.UNKNOWN),
        ],
    )
    def test_aliases(self, raw, expected):
        assert parse_contact_preference(raw) == expected


class TestWebsiteNormalisation:
    def test_basic_fields(self):
        payload = WebsiteLeadPayload(
            event_id="evt-1",
            name="Asha Verma",
            email="ASHA@BrightFuture.IN",
            phone="+91 98765 43210",
            company="Bright Future Academy",
            message="  We need a website.\n\n\nBudget is 3 lakh.  ",
            preferred_contact="WhatsApp",
        )
        normalized = normalize_website_payload(payload)
        assert normalized.source == "website"
        assert normalized.event_id == "evt-1"
        assert normalized.customer_name == "Asha Verma"
        assert normalized.email == "asha@brightfuture.in"
        assert normalized.phone == "+919876543210"
        assert normalized.company_name == "Bright Future Academy"
        assert normalized.contact_preference == ContactPreference.WHATSAPP
        assert normalized.message == "We need a website.\n\nBudget is 3 lakh."
        assert normalized.message_fingerprint == message_fingerprint(normalized.message)
        assert normalized.payload_hash

    def test_extracts_email_and_phone_from_message(self):
        payload = WebsiteLeadPayload(
            event_id="evt-2",
            message="Reach me at hello@example.com or call 98765 43210 about a mobile app.",
        )
        normalized = normalize_website_payload(payload)
        assert normalized.email == "hello@example.com"
        assert normalized.phone == "+919876543210"

    def test_declared_fields_are_passed_through(self):
        payload = WebsiteLeadPayload(
            event_id="evt-3",
            email="lead@example.com",
            message="Interested in your services.",
            service_interest="mobile app",
            budget="4 lakh",
        )
        normalized = normalize_website_payload(payload)
        assert normalized.declared_service == "mobile app"
        assert normalized.declared_budget == "4 lakh"

    def test_unusable_phone_raises_normalization_error(self):
        # Seven digits passes the form schema but is not a plausible phone number.
        payload = WebsiteLeadPayload(event_id="evt-4", phone="1234567", message="Need a website.")
        with pytest.raises(NormalizationError):
            normalize_website_payload(payload)

    def test_contact_requirement_enforced_at_normalisation(self):
        # The schema allows message-only payloads so contact details can be
        # extracted from the message text; normalisation enforces a usable contact.
        payload = WebsiteLeadPayload(event_id="evt-5", message="Need a website.")
        with pytest.raises(NormalizationError):
            normalize_website_payload(payload)

    def test_schema_rejects_invalid_email(self):
        with pytest.raises(ValidationError):
            WebsiteLeadPayload(event_id="evt-6", email="not-an-email", message="Need a website.")

    def test_schema_rejects_blank_message(self):
        with pytest.raises(ValidationError):
            WebsiteLeadPayload(event_id="evt-7", email="a@b.co", message="   ")


class TestInstagramNormalisation:
    def test_dm_event(self):
        payload = InstagramWebhookPayload(
            event_id="ig-evt-1",
            event_type="dm",
            sender={"id": "ig_123", "username": "priya"},
            message={"mid": "m1", "text": "Mujhe website banwani hai. Email: priya@example.in"},
        )
        normalized = normalize_instagram_payload(payload)
        assert normalized.source == "instagram"
        assert normalized.external_lead_id == "ig_123"
        assert normalized.sender_handle == "priya"
        assert normalized.contact_preference == ContactPreference.INSTAGRAM_DM
        assert normalized.email == "priya@example.in"
        assert normalized.message == "Mujhe website banwani hai. Email: priya@example.in"

    def test_comment_event_uses_comment_text(self):
        payload = InstagramWebhookPayload(
            event_id="ig-evt-2",
            event_type="comment",
            sender={"id": "ig_456"},
            comment_text="Do you build websites? Need one for my cafe, budget 2 lakh.",
        )
        normalized = normalize_instagram_payload(payload)
        assert normalized.message.startswith("Do you build websites?")
        assert normalized.contact_preference == ContactPreference.INSTAGRAM_DM

    def test_lead_form_event_combines_declared_fields(self):
        payload = InstagramWebhookPayload(
            event_id="ig-evt-3",
            event_type="lead_form",
            sender={"id": "ig_789"},
            full_name="Farhan Ali",
            email="farhan@alissports.in",
            service_interest="mobile app",
            budget="4 lakh",
        )
        normalized = normalize_instagram_payload(payload)
        assert normalized.customer_name == "Farhan Ali"
        assert normalized.email == "farhan@alissports.in"
        assert normalized.declared_service == "mobile app"
        assert "Service interest: mobile app" in normalized.message
        assert "Budget: 4 lakh" in normalized.message
        assert normalized.contact_preference == ContactPreference.UNKNOWN

    def test_schema_requires_some_content(self):
        with pytest.raises(ValidationError):
            InstagramWebhookPayload(event_id="ig-evt-4", sender={"id": "ig_000"})
