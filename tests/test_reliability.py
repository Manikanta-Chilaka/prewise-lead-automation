"""Reliability tests: LLM retries/repair/fallback, database failures, live-mode config."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.ai.client import build_ai_client
from app.api.routes import get_ai_client
from app.config import Settings, get_settings
from app.core.exceptions import AIConfigurationError, LLMPermanentError, LLMTransientError
from app.models.database import get_engine, get_session_factory
from app.models.lead import FailedEvent
from tests.helpers import hot_website_payload, website_payload
from tests.test_qualification import ScriptedClient, llm_response

VALID_EXTRACTION = (
    '{"service_required": "web_development", '
    '"business_requirement": "We need a website for our academy with course pages and an enquiry form.", '
    '"budget": "3 lakh", "budget_band": "medium", "timeline": "next month", '
    '"timeline_band": "short", "intent": "new_project", "decision_authority": "unknown", '
    '"confidence": 0.85}'
)


def _use_script(app, script):
    client = ScriptedClient(script)
    app.dependency_overrides[get_ai_client] = lambda: client
    return client


class TestLLMReliability:
    def test_transient_error_is_retried(self, app, client):
        scripted = _use_script(app, [LLMTransientError("timeout"), llm_response(VALID_EXTRACTION)])

        response = client.post("/leads/website", json=website_payload())
        assert response.status_code == 201
        lead = response.json()["lead"]
        assert lead["status"] == "Follow-up Sent"
        assert lead["category"] == "Warm"
        assert scripted.generate_calls == 2
        assert scripted.repair_calls == 0

        history = client.get(f"/leads/{lead['id']}/history").json()
        completed = next(
            activity
            for activity in history["activities"]
            if activity["activity_type"] == "qualification_completed"
        )
        assert completed["details"]["attempts"] == 2
        assert completed["details"]["repair_attempted"] is False

    def test_invalid_output_is_repaired(self, app, client):
        scripted = _use_script(app, [llm_response("this is not json"), llm_response(VALID_EXTRACTION)])

        response = client.post("/leads/website", json=website_payload())
        assert response.status_code == 201
        lead = response.json()["lead"]
        assert lead["status"] == "Follow-up Sent"
        assert lead["extraction_fallback_used"] is False
        assert scripted.repair_calls == 1

        history = client.get(f"/leads/{lead['id']}/history").json()
        completed = next(
            activity
            for activity in history["activities"]
            if activity["activity_type"] == "qualification_completed"
        )
        assert completed["details"]["repair_attempted"] is True
        assert completed["details"]["attempts"] == 2

    def test_llm_failure_falls_back_to_human_review(self, app, client):
        _use_script(app, [LLMPermanentError("authentication failed")])

        response = client.post("/leads/website", json=website_payload())
        assert response.status_code == 201
        body = response.json()
        lead = body["lead"]
        assert lead["status"] == "Handed Over"
        assert lead["routing_action"] == "handover_low_confidence"
        assert lead["needs_human_review"] is True
        assert lead["owner"] == "human_review_queue"
        assert lead["extraction_fallback_used"] is True
        assert lead["confidence"] == 0.15
        assert lead["category"] == "Cold"
        assert lead["score"] <= 15
        assert body["message_sent"] is False
        assert lead["message_count"] == 0
        assert lead["review_tasks"][0]["reason"] == "extraction_fallback"
        assert lead["review_tasks"][0]["priority"] == "medium"
        # Contact details supplied by the form are still kept.
        assert lead["email"] == "asha@brightfuture.in"

        history = client.get(f"/leads/{lead['id']}/history").json()
        activity_types = [activity["activity_type"] for activity in history["activities"]]
        assert "qualification_fallback" in activity_types
        audit_actions = [log["action"] for log in history["audit_logs"]]
        assert "llm_fallback_used" in audit_actions

        session = get_session_factory()()
        try:
            events = session.scalars(select(FailedEvent)).all()
        finally:
            session.close()
        assert any(event.event_type == "llm_extraction_failed" for event in events)

    def test_transient_errors_exhausted_falls_back(self, app, client):
        scripted = _use_script(app, [LLMTransientError("timeout")] * 3)

        response = client.post("/leads/website", json=website_payload())
        assert response.status_code == 201
        lead = response.json()["lead"]
        assert lead["extraction_fallback_used"] is True
        assert lead["routing_action"] == "handover_low_confidence"
        assert scripted.generate_calls == 3  # 1 initial attempt + 2 retries


class TestDatabaseFailures:
    def test_database_error_returns_503_and_writes_fallback_log(self, app, client, app_env):
        with get_engine().begin() as connection:
            connection.exec_driver_sql("DROP TABLE leads")

        response = client.post("/leads/website", json=hot_website_payload())
        assert response.status_code == 503
        body = response.json()
        assert body["error"]["code"] == "database_unavailable"
        assert "temporarily unavailable" in body["error"]["message"]

        fallback_path = app_env["fallback_path"]
        assert fallback_path.exists()
        content = fallback_path.read_text(encoding="utf-8")
        assert "database_error" in content


class TestLiveModeConfiguration:
    def test_live_mode_without_api_key_raises(self):
        settings = Settings(llm_mode="live", llm_api_key=None)
        with pytest.raises(AIConfigurationError):
            build_ai_client(settings)

    def test_live_mode_without_api_key_returns_500(self, client, monkeypatch):
        monkeypatch.setenv("LLM_MODE", "live")
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        get_settings.cache_clear()

        response = client.post("/leads/website", json=website_payload())
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "ai_configuration_error"


class TestSimulatedDeliveryFailureFlag:
    def test_global_simulation_flag_fails_delivery(self, client, monkeypatch):
        monkeypatch.setenv("SIMULATE_DELIVERY_FAILURE", "true")
        get_settings.cache_clear()

        response = client.post("/leads/website", json=hot_website_payload())
        assert response.status_code == 201
        body = response.json()
        lead = body["lead"]
        assert body["message_sent"] is False
        assert lead["status"] == "Scored"
        assert lead["message_count"] == 0
        assert lead["messages"][0]["status"] == "failed"
