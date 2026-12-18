"""Idempotency and duplicate-detection tests (through the real API)."""

from __future__ import annotations

from tests.helpers import (
    hot_website_payload,
    instagram_payload,
    website_payload,
)


def _post_website(client, payload):
    return client.post("/leads/website", json=payload)


def _post_instagram(client, payload):
    return client.post("/leads/instagram", json=payload)


class TestIdempotentReplay:
    def test_same_event_returns_existing_lead(self, client):
        first = _post_website(client, hot_website_payload())
        assert first.status_code == 201
        lead_id = first.json()["lead"]["id"]
        message_count = first.json()["lead"]["message_count"]

        second = _post_website(client, hot_website_payload())
        body = second.json()
        assert second.status_code == 200
        assert body["duplicate"] is True
        assert body["idempotent_replay"] is True
        assert body["message_sent"] is False
        assert body["lead"]["id"] == lead_id
        assert body["lead"]["message_count"] == message_count
        assert len(body["lead"]["messages"]) == 1

        listing = client.get("/leads").json()
        assert listing["total"] == 1

    def test_replay_is_recorded_in_history(self, client):
        lead_id = _post_website(client, hot_website_payload()).json()["lead"]["id"]
        _post_website(client, hot_website_payload())
        history = client.get(f"/leads/{lead_id}/history").json()
        activity_types = [activity["activity_type"] for activity in history["activities"]]
        assert activity_types.count("lead_captured") == 1
        assert "idempotent_replay" in activity_types
        audit_actions = [log["action"] for log in history["audit_logs"]]
        assert "idempotent_replay" in audit_actions

    def test_same_event_id_on_other_source_is_not_a_replay(self, client):
        first = _post_website(client, website_payload(event_id="shared-event"))
        assert first.status_code == 201

        second = _post_instagram(
            client,
            instagram_payload(
                "We need a mobile app for our gym. Budget is 2 lakh.",
                event_id="shared-event",
            ),
        )
        body = second.json()
        assert second.status_code == 201
        assert body["duplicate"] is False
        assert body["idempotent_replay"] is False
        assert body["lead"]["id"] != first.json()["lead"]["id"]


class TestDuplicateLeadDetection:
    def test_same_email_different_event(self, client):
        first = _post_website(client, website_payload())
        first_id = first.json()["lead"]["id"]

        second = _post_website(
            client,
            website_payload(
                event_id="evt-website-2",
                message="We also need SEO services. Budget is 1 lakh.",
            ),
        )
        body = second.json()
        assert second.status_code == 200
        assert body["duplicate"] is True
        assert body["idempotent_replay"] is False
        assert body["message_sent"] is False
        assert body["lead"]["id"] == first_id
        assert body["lead"]["message_count"] == first.json()["lead"]["message_count"]

        history = client.get(f"/leads/{first_id}/history").json()
        activities = {activity["activity_type"] for activity in history["activities"]}
        assert "duplicate_detected" in activities

    def test_same_email_is_case_insensitive(self, client):
        first = _post_website(client, website_payload(email="Asha@BrightFuture.IN"))
        second = _post_website(
            client,
            website_payload(event_id="evt-website-2", email="asha@brightfuture.in"),
        )
        assert second.status_code == 200
        assert second.json()["duplicate"] is True
        assert second.json()["lead"]["id"] == first.json()["lead"]["id"]

    def test_same_phone_different_formatting(self, client):
        first = _post_website(
            client, website_payload(email=None, phone="+91 98765 43210")
        )
        second = _post_website(
            client,
            website_payload(
                event_id="evt-website-2",
                email=None,
                phone="98765-43210",
                message="Following up on my website enquiry.",
            ),
        )
        assert second.status_code == 200
        assert second.json()["duplicate"] is True
        assert second.json()["lead"]["id"] == first.json()["lead"]["id"]

    def test_cross_channel_duplicate_by_phone(self, client):
        first = _post_website(
            client, website_payload(email=None, phone="+91 98765 43210")
        )
        second = _post_instagram(
            client,
            instagram_payload(
                "Hi, call me on 98765 43210. We need a mobile app for our clinic.",
            ),
        )
        assert second.status_code == 200
        body = second.json()
        assert body["duplicate"] is True
        assert body["idempotent_replay"] is False
        assert body["lead"]["id"] == first.json()["lead"]["id"]

    def test_cross_channel_duplicate_by_message_text(self, client):
        message = "We need an e-commerce website with online payments and delivery tracking."
        first = _post_website(client, website_payload(message=message))
        second = _post_instagram(
            client,
            instagram_payload(
                "We need an e-commerce website with online payments and delivery tracking!",
            ),
        )
        assert second.status_code == 200
        assert second.json()["duplicate"] is True
        assert second.json()["lead"]["id"] == first.json()["lead"]["id"]

    def test_different_lead_is_not_a_duplicate(self, client):
        first = _post_website(client, website_payload())
        second = _post_website(
            client,
            website_payload(
                event_id="evt-website-2",
                name="Vikram Singh",
                email="vikram@singhmotors.in",
                phone="+91 90000 11111",
                company="Singh Motors",
                message="We need a new website with online booking. Budget is 6 lakh.",
            ),
        )
        assert second.status_code == 201
        assert second.json()["duplicate"] is False
        assert second.json()["lead"]["id"] != first.json()["lead"]["id"]
        assert client.get("/leads").json()["total"] == 2
