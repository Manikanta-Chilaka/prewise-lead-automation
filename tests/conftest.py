"""Shared pytest fixtures.

Every test gets its own temporary SQLite database and failed-events fallback
file, so tests never touch the developer's ``data/`` folder and never depend
on each other's state. The LLM always runs in deterministic ``mock`` mode.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import get_settings  # noqa: E402
from app.models.database import init_db, reset_engine  # noqa: E402


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    """Point the application at a fresh temporary database for one test."""
    db_path = tmp_path / "test_leads.db"
    fallback_path = tmp_path / "failed_events.jsonl"

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("FAILED_EVENTS_FALLBACK_PATH", str(fallback_path))
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("PROMPT_VERSION", "v2_guarded")
    monkeypatch.setenv("SIMULATE_DELIVERY_FAILURE", "false")
    monkeypatch.setenv("MAX_MESSAGES_PER_LEAD", "2")
    monkeypatch.setenv("LLM_RETRY_BACKOFF_SECONDS", "0")
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    get_settings.cache_clear()
    reset_engine()
    init_db()

    yield {"db_path": db_path, "fallback_path": fallback_path}

    get_settings.cache_clear()
    reset_engine()


@pytest.fixture()
def app(app_env):
    from app.main import create_app

    return create_app()


@pytest.fixture()
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client
