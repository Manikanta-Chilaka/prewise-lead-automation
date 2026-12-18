"""Streamlit dashboard for the Prewise AI Lead Automation System.

Run from the project root:

    streamlit run dashboard.py

The dashboard talks to the real FastAPI app in-process through Starlette's
``TestClient`` (so no separate server is required) and uses the same SQLite
database configured by ``DATABASE_URL``. In the default mock LLM mode it needs
no API keys.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
REPORT_JSON = PROJECT_ROOT / "app" / "evaluation" / "reports" / "evaluation_mock.json"
REPORT_MD = PROJECT_ROOT / "app" / "evaluation" / "reports" / "evaluation_mock.md"

CATEGORIES = ["Hot", "Warm", "Cold"]
STATUSES = [
    "New",
    "Qualifying",
    "Scored",
    "Follow-up Sent",
    "Handed Over",
    "Closed",
    "Opted-out",
]


@st.cache_resource
def get_client():
    """Create one in-process API client for the lifetime of the server."""
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    client.__enter__()
    return client


def _body(response) -> dict:
    try:
        return response.json()
    except Exception:
        return {"error": {"code": "invalid_response", "message": response.text[:300]}}


def _error_text(body: dict) -> str:
    error = body.get("error") or {}
    return f"{error.get('code', 'error')}: {error.get('message', 'Unexpected error')}"


def flash(kind: str, message: str) -> None:
    st.session_state["flash"] = (kind, message)


def show_flash() -> None:
    item = st.session_state.pop("flash", None)
    if not item:
        return
    kind, message = item
    renderer = {
        "success": st.success,
        "warning": st.warning,
        "error": st.error,
        "info": st.info,
    }.get(kind, st.info)
    renderer(message)


def pct(value) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%"


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def lead_label(lead_id: str, lookup: dict[str, dict]) -> str:
    lead = lookup.get(lead_id, {})
    name = lead.get("customer_name") or lead.get("company_name") or lead.get("sender_handle") or "unknown"
    return f"{lead_id} - {name} ({lead.get('category') or 'unscored'}, {lead.get('status')})"


# ---------------------------------------------------------------------------
# Sidebar: simulate an inbound lead
# ---------------------------------------------------------------------------
def sidebar_intake(client) -> None:
    st.sidebar.header("Simulate an inbound lead")
    st.sidebar.caption("Creates a real webhook event through the API.")

    with st.sidebar.form("intake_form"):
        source_label = st.selectbox("Source", ["Website form", "Instagram DM"])
        name = st.text_input("Name", placeholder="e.g. Asha Verma")
        email = st.text_input("Email", placeholder="e.g. asha@example.in")
        phone = st.text_input("Phone", placeholder="e.g. +91 98765 43210")
        company = st.text_input("Company (website only)", placeholder="e.g. Bright Future Academy")
        service_interest = st.text_input("Service interest (optional)", placeholder="e.g. mobile app")
        budget = st.text_input("Declared budget (optional)", placeholder="e.g. 3 lakh")
        preferred_contact = st.selectbox(
            "Preferred contact (website only)", ["", "email", "phone", "whatsapp"]
        )
        message = st.text_area(
            "Message",
            placeholder="Describe what the lead wants, budget, timeline and who they are.",
            height=120,
        )
        submitted = st.form_submit_button("Submit lead")

    if not submitted:
        return

    if not _clean(message):
        flash("error", "Message is required.")
        return

    event_id = f"dash-{uuid.uuid4().hex[:10]}"
    if source_label == "Website form":
        payload = {
            "event_id": event_id,
            "name": _clean(name),
            "email": _clean(email),
            "phone": _clean(phone),
            "company": _clean(company),
            "message": message.strip(),
            "service_interest": _clean(service_interest),
            "budget": _clean(budget),
            "preferred_contact": _clean(preferred_contact),
        }
        response = client.post("/leads/website", json=payload)
    else:
        payload = {
            "object": "instagram",
            "event_id": event_id,
            "event_type": "dm",
            "sender": {"id": f"dash_{uuid.uuid4().hex[:6]}", "username": "dashboard_user"},
            "message": {"mid": f"mid-{event_id}", "text": message.strip()},
            "full_name": _clean(name),
            "email": _clean(email),
            "phone": _clean(phone),
            "service_interest": _clean(service_interest),
            "budget": _clean(budget),
        }
        response = client.post("/leads/instagram", json=payload)

    body = _body(response)
    if response.status_code >= 400:
        flash("error", f"Lead rejected ({response.status_code}) - {_error_text(body)}")
        return
    lead = body.get("lead", {})
    summary = (
        f"Lead {lead.get('id')} captured: {lead.get('category') or 'unscored'} "
        f"(score {lead.get('score')}), routing {lead.get('routing_action')}, "
        f"status {lead.get('status')}, message sent: {body.get('message_sent')}"
    )
    if body.get("duplicate"):
        flash("info", f"Duplicate detected - existing lead returned. {summary}")
    else:
        flash("success", summary)
    st.session_state["selected_lead"] = lead.get("id")


# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------
def render_overview(items: list[dict]) -> None:
    total = len(items)
    hot = sum(1 for item in items if item.get("category") == "Hot")
    warm = sum(1 for item in items if item.get("category") == "Warm")
    cold = sum(1 for item in items if item.get("category") == "Cold")
    review = sum(1 for item in items if item.get("needs_human_review"))
    handed_over = sum(1 for item in items if item.get("status") == "Handed Over")
    followed_up = sum(1 for item in items if item.get("status") == "Follow-up Sent")
    opted_out = sum(1 for item in items if item.get("status") == "Opted-out")

    columns = st.columns(4)
    columns[0].metric("Total leads", total)
    columns[1].metric("Hot", hot)
    columns[2].metric("Warm", warm)
    columns[3].metric("Cold", cold)

    columns = st.columns(4)
    columns[0].metric("Needs human review", review)
    columns[1].metric("Handed over", handed_over)
    columns[2].metric("Follow-up sent", followed_up)
    columns[3].metric("Opted-out", opted_out)

    if not items:
        st.info("No leads yet. Submit a lead from the sidebar to get started.")
        return

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Leads")
        rows = [
            {
                "lead_id": item["id"],
                "source": item["source"],
                "name": item.get("customer_name") or item.get("company_name") or "",
                "category": item.get("category"),
                "score": item.get("score"),
                "status": item["status"],
                "routing": item.get("routing_action"),
                "review": "yes" if item.get("needs_human_review") else "",
                "owner": item.get("owner"),
            }
            for item in items
        ]
        st.dataframe(rows, hide_index=True)

    with right:
        st.subheader("Category mix")
        st.dataframe(
            [{"category": category, "leads": sum(1 for i in items if i.get("category") == category)}
             for category in CATEGORIES + [None]],
            hide_index=True,
        )
        st.subheader("Status mix")
        st.dataframe(
            [{"status": status, "leads": sum(1 for i in items if i.get("status") == status)}
             for status in STATUSES],
            hide_index=True,
        )


def render_detail(client, items: list[dict]) -> None:
    lookup = {item["id"]: item for item in items}
    if not items:
        st.info("No leads yet. Submit a lead from the sidebar first.")
        return

    with st.expander("Filters", expanded=True):
        columns = st.columns(4)
        categories = columns[0].multiselect("Category", CATEGORIES)
        statuses = columns[1].multiselect("Status", STATUSES)
        sources = columns[2].multiselect("Source", ["website", "instagram"])
        review_only = columns[3].checkbox("Needs human review only")

    filtered = [
        item
        for item in items
        if (not categories or item.get("category") in categories)
        and (not statuses or item.get("status") in statuses)
        and (not sources or item.get("source") in sources)
        and (not review_only or item.get("needs_human_review"))
    ]
    if not filtered:
        st.info("No leads match the current filters.")
        return

    options = [item["id"] for item in filtered]
    current = st.session_state.get("selected_lead")
    default_index = options.index(current) if current in options else 0
    selected_id = st.selectbox(
        "Select lead",
        options,
        index=default_index,
        format_func=lambda lead_id: lead_label(lead_id, lookup),
    )
    st.session_state["selected_lead"] = selected_id

    response = client.get(f"/leads/{selected_id}")
    body = _body(response)
    if response.status_code >= 400:
        st.error(f"Could not load lead: {_error_text(body)}")
        return
    lead = body

    header = st.columns(4)
    header[0].metric("Category", lead.get("category") or "unscored")
    header[1].metric("Score", lead.get("score") if lead.get("score") is not None else "n/a")
    header[2].metric("Confidence", f"{lead.get('confidence', 0):.2f}")
    header[3].metric("Status", lead.get("status"))

    st.caption(
        f"Lead {lead['id']} | source {lead['source']} | routing {lead.get('routing_action')} | "
        f"owner {lead.get('owner')} | prompt {lead.get('prompt_version')} | model {lead.get('llm_model')}"
    )

    left, right = st.columns(2)
    with left:
        st.subheader("Qualification")
        st.dataframe(
            [
                {"field": "Customer", "value": lead.get("customer_name") or "-"},
                {"field": "Company", "value": lead.get("company_name") or "-"},
                {"field": "Email", "value": lead.get("email") or "-"},
                {"field": "Phone", "value": lead.get("phone") or "-"},
                {"field": "Service required", "value": lead.get("service_required") or "-"},
                {"field": "Business requirement", "value": lead.get("business_requirement") or "-"},
                {"field": "Budget", "value": f"{lead.get('budget') or '-'} ({lead.get('budget_band') or '-'})"},
                {"field": "Timeline", "value": f"{lead.get('timeline') or '-'} ({lead.get('timeline_band') or '-'})"},
                {"field": "Decision authority", "value": lead.get("decision_authority") or "-"},
                {"field": "Intent", "value": lead.get("intent") or "-"},
                {"field": "Contact preference", "value": lead.get("contact_preference") or "-"},
                {"field": "Missing info", "value": ", ".join(lead.get("missing_critical_info") or []) or "-"},
            ],
            hide_index=True,
        )

    with right:
        st.subheader("Score breakdown")
        breakdown = lead.get("score_breakdown") or {}
        st.dataframe(
            [{"component": key, "points": value} for key, value in breakdown.items()],
            hide_index=True,
        )
        st.write(lead.get("score_reason") or "No score reason recorded.")
        if lead.get("positive_signals"):
            st.markdown("**Positive signals:** " + "; ".join(lead["positive_signals"]))
        if lead.get("negative_signals"):
            st.markdown("**Negative signals:** " + "; ".join(lead["negative_signals"]))
        if lead.get("clarifying_questions"):
            st.markdown("**Clarifying questions:**")
            for question in lead["clarifying_questions"]:
                st.markdown(f"- {question}")

    flags = []
    if lead.get("needs_human_review"):
        flags.append("needs_human_review")
    if lead.get("is_sensitive"):
        flags.append(f"sensitive:{lead.get('sensitivity_type')}")
    if lead.get("is_opt_out"):
        flags.append("opt_out")
    if lead.get("is_spam"):
        flags.append("spam")
    if lead.get("prompt_injection_detected"):
        flags.append("prompt_injection")
    if lead.get("extraction_fallback_used"):
        flags.append("extraction_fallback")
    st.markdown("**Flags:** " + (", ".join(flags) if flags else "none"))

    tasks = lead.get("review_tasks") or []
    if tasks:
        st.subheader("Human review tasks")
        st.dataframe(
            [
                {
                    "reason": task.get("reason"),
                    "priority": task.get("priority"),
                    "status": task.get("status"),
                    "assigned_to": task.get("assigned_to"),
                }
                for task in tasks
            ],
            hide_index=True,
        )

    st.subheader("Messages")
    messages = lead.get("messages") or []
    if not messages:
        st.caption("No messages recorded for this lead.")
    for message in messages:
        title = (
            f"#{message['id']} {message.get('direction')} {message.get('message_type')} "
            f"via {message.get('channel')} - {message.get('status')}"
        )
        with st.expander(title):
            st.caption(message.get("delivery_note") or "")
            st.text(message.get("body") or "")

    with st.expander("Original message"):
        st.text(lead.get("original_message") or "")

    history_response = client.get(f"/leads/{selected_id}/history")
    history = _body(history_response)
    if history_response.status_code < 400:
        with st.expander("Activity timeline and audit logs"):
            st.markdown("**Activities**")
            st.dataframe(
                [
                    {
                        "type": activity.get("activity_type"),
                        "description": activity.get("description"),
                        "created_at": activity.get("created_at"),
                    }
                    for activity in history.get("activities", [])
                ],
                hide_index=True,
            )
            st.markdown("**Audit logs**")
            st.dataframe(
                [
                    {
                        "action": log.get("action"),
                        "actor": log.get("actor"),
                        "details": log.get("details"),
                        "created_at": log.get("created_at"),
                    }
                    for log in history.get("audit_logs", [])
                ],
                hide_index=True,
            )

    st.subheader("Actions")
    columns = st.columns(4)

    if columns[0].button("Send follow-up", key="action_followup"):
        result = client.post(f"/leads/{selected_id}/follow-up")
        payload = _body(result)
        if result.status_code >= 400:
            flash("error", f"Follow-up blocked ({result.status_code}) - {_error_text(payload)}")
        elif payload.get("sent"):
            message = payload.get("message") or {}
            flash("success", f"Follow-up sent via {message.get('channel')} (simulated).")
        else:
            flash("warning", f"Follow-up not delivered: {payload.get('reason')}")
        st.rerun()

    if columns[1].button("Re-qualify (re-run AI)", key="action_requalify"):
        result = client.post(f"/leads/{selected_id}/qualify")
        payload = _body(result)
        if result.status_code >= 400:
            flash("error", f"Re-qualify blocked ({result.status_code}) - {_error_text(payload)}")
        else:
            lead_after = payload.get("lead") or {}
            flash(
                "success",
                f"Re-qualified: {lead_after.get('category')} (score {lead_after.get('score')}), "
                f"routing {lead_after.get('routing_action')}, status {lead_after.get('status')}.",
            )
        st.rerun()

    if columns[2].button("Hand over to human", key="action_handover"):
        result = client.post(
            f"/leads/{selected_id}/handover",
            json={"reason": "Manual handover from dashboard", "priority": "high"},
        )
        payload = _body(result)
        if result.status_code >= 400:
            flash("error", f"Handover failed ({result.status_code}) - {_error_text(payload)}")
        else:
            flash("success", f"Lead handed over to {payload.get('owner')}.")
        st.rerun()

    if columns[3].button("Mark opted-out", key="action_optout"):
        result = client.post(
            f"/leads/{selected_id}/opt-out",
            json={"reason": "Manual opt-out recorded from dashboard", "channel": "dashboard"},
        )
        payload = _body(result)
        if result.status_code >= 400:
            flash("error", f"Opt-out failed ({result.status_code}) - {_error_text(payload)}")
        else:
            flash("success", "Lead marked as Opted-out. Automated messages are now blocked.")
        st.rerun()


def render_evaluation() -> None:
    if not REPORT_JSON.exists():
        st.info(
            "No evaluation report found yet. Generate it with:\n\n"
            "    python -m app.evaluation.run_evaluation"
        )
        return

    report = json.loads(REPORT_JSON.read_text(encoding="utf-8"))
    dataset = report.get("dataset", {})
    st.caption(
        f"Dataset: {dataset.get('total')} labelled entries "
        f"({dataset.get('new_lead_entries')} new-lead cases + {dataset.get('duplicate_entries')} duplicate cases) | "
        f"mode: {report.get('mode')} | generated: {report.get('generated_at')}"
    )

    rows = []
    for variant_name, result in report.get("variants", {}).items():
        rows.append(
            {
                "variant": variant_name,
                "entries passed": f"{result['entries_passed']}/{result['entries_total']}",
                "pass rate": pct(result["pass_rate"]),
                "category accuracy": pct(result["classification"]["accuracy"]),
                "hot recall": pct(result["hot_recall"]),
                "macro F1": f"{result['classification']['macro_f1']:.3f}",
                "routing accuracy": pct(result["routing_accuracy"]),
                "field accuracy": pct(result["field_accuracy"]["overall"]),
                "guardrail accuracy": pct(result["guardrail_flag_accuracy"]["overall"]),
                "duplicate handling": pct(result["duplicate_handling_accuracy"]),
                "review recall": pct(result["human_review_recall"]),
                "unsafe automations": len(result["unsafe_automation_incidents"]),
                "LLM calls": result["llm"]["calls"],
                "tokens": result["llm"]["total_tokens"],
                "cost (USD)": result["llm"]["estimated_cost_usd"],
                "avg latency (ms)": result["latency"]["avg_ms"],
            }
        )
    st.subheader("Headline comparison")
    st.dataframe(rows, hide_index=True)

    for variant_name, result in report.get("variants", {}).items():
        st.subheader(f"Variant: {variant_name}")
        failures = result.get("failures") or []
        if failures:
            st.markdown(f"**Failed entries ({len(failures)}):**")
            st.dataframe(
                [
                    {
                        "id": failure.get("id"),
                        "group": failure.get("group"),
                        "failed checks": ", ".join(failure.get("failed_checks") or []),
                        "description": failure.get("description"),
                    }
                    for failure in failures
                ],
                hide_index=True,
            )
        else:
            st.markdown("**Failed entries:** none")
        if result.get("unsafe_automation_incidents"):
            st.markdown(
                "**Unsafe automations:** " + ", ".join(result["unsafe_automation_incidents"])
            )
        else:
            st.markdown("**Unsafe automations:** none")
        per_class = result["classification"].get("per_class", {})
        st.dataframe(
            [
                {
                    "category": label,
                    "precision": f"{values['precision']:.3f}",
                    "recall": f"{values['recall']:.3f}",
                    "f1": f"{values['f1']:.3f}",
                    "support": values["support"],
                }
                for label, values in per_class.items()
            ],
            hide_index=True,
        )

    with st.expander("Caveats and limitations"):
        for caveat in report.get("caveats", []):
            st.markdown(f"- {caveat}")

    if REPORT_MD.exists():
        with st.expander("Full markdown report"):
            st.markdown(REPORT_MD.read_text(encoding="utf-8"))


def main() -> None:
    st.set_page_config(page_title="Prewise Lead Automation", layout="wide")
    client = get_client()

    st.title("Prewise AI Lead Automation")
    st.caption("Instagram and website leads -> normalise -> de-duplicate -> AI qualify -> score -> route -> follow up")

    health_response = client.get("/health")
    health = _body(health_response)
    if health_response.status_code == 200:
        st.caption(
            f"API {health.get('status')} | v{health.get('version')} | LLM mode: {health.get('llm_mode')} "
            f"({health.get('llm_model')}) | prompt: {health.get('prompt_version')} | database: {health.get('database')}"
        )
    else:
        st.error(f"Health check failed: {_error_text(health)}")

    sidebar_intake(client)
    show_flash()

    leads_response = client.get("/leads", params={"limit": 200})
    leads_body = _body(leads_response)
    if leads_response.status_code >= 400:
        st.error(f"Could not load leads: {_error_text(leads_body)}")
        return
    items = leads_body.get("items", [])

    tab_overview, tab_detail, tab_eval = st.tabs(["Pipeline overview", "Leads and actions", "Evaluation results"])
    with tab_overview:
        render_overview(items)
    with tab_detail:
        render_detail(client, items)
    with tab_eval:
        render_evaluation()


main()
