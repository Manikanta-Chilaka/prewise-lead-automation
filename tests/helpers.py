"""Payload factories shared by the test modules."""

from __future__ import annotations

from typing import Any


def website_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": "evt-website-1",
        "name": "Asha Verma",
        "email": "asha@brightfuture.in",
        "phone": "+91 98765 43210",
        "company": "Bright Future Academy",
        "message": "We need a website for our academy. Budget is 3 lakh. Launch within 1 month.",
    }
    payload.update(overrides)
    return payload


def hot_website_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": "evt-hot-1",
        "name": "Rahul Sharma",
        "email": "rahul@acmetech.in",
        "phone": "+91 98111 22233",
        "company": "Acme Tech",
        "message": (
            "Hi, I am Rahul Sharma, founder of Acme Tech. We need an AI customer support chatbot "
            "integrated with our website and WhatsApp. Budget is around 8 lakh rupees and we want "
            "to start within 2 weeks. Please call me on +91 98111 22233."
        ),
    }
    payload.update(overrides)
    return payload


def warm_instagram_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "object": "instagram",
        "event_id": "evt-instagram-warm-1",
        "event_type": "dm",
        "sender": {"id": "ig_boutique_1", "username": "pune_boutique"},
        "message": {
            "mid": "mid-warm-1",
            "text": (
                "Hi, we want a website for our store. Budget is around 2 lakh. "
                "Not in a hurry, planning for next 2 months."
            ),
        },
    }
    payload.update(overrides)
    return payload


def instagram_payload(text: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "object": "instagram",
        "event_id": "evt-instagram-1",
        "event_type": "dm",
        "sender": {"id": "ig_user_1", "username": "test_user"},
        "message": {"mid": "mid-1", "text": text},
    }
    payload.update(overrides)
    return payload
