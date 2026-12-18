# Mini PRD - AI Lead Automation for Prewise

## 1. Problem

Prewise (a technology services company) receives enquiries from Instagram (DMs, comments, lead forms) and its website contact form. Today each enquiry is read manually, qualified inconsistently and followed up late. Slow or inconsistent handling loses Hot leads, while generic automation risks spamming cold contacts, mishandling complaints and falling for prompt-injection tricks.

## 2. Goal

Build a working, explainable lead automation pipeline that:

- captures leads from Instagram and website webhooks,
- uses an LLM to turn free-text messages into structured qualification facts,
- scores and categorises leads with deterministic, auditable rules,
- routes each lead to the right action (consultation invite, follow-up, nurture, park, opt-out, human handover),
- never lets an uncertain, sensitive or manipulated lead receive an unsafe automated message,
- records everything for audit and improvement.

## 3. Users

| Persona | Needs |
|---|---|
| Sales team | Prioritised Hot/Warm leads, a reason for every score, no duplicate leads |
| Support team | Complaints, legal threats and explicit human requests routed immediately with context |
| Operations / founder | Metrics (Hot recall, routing accuracy, unsafe automation rate), cost and latency, a way to retune scoring |
| Developer / reviewer | Simple architecture, clear code, tests, evaluation evidence, easy provider swap |

## 4. Non-goals (explicitly out of scope)

- Real Instagram / WhatsApp / email / SMS delivery (delivery is simulated with testable failure hooks).
- Authentication, multi-tenant isolation and user management.
- A production CRM UI (the Streamlit dashboard is for demonstration and operations visibility).
- Multi-agent frameworks, vector databases, message brokers or microservices.
- Fine-tuning or training models.

## 5. Functional requirements

| ID | Requirement |
|---|---|
| FR-1 | Accept Instagram DM, comment and lead-form webhooks at `POST /leads/instagram` and website form submissions at `POST /leads/website`. |
| FR-2 | Normalise both sources into one internal lead shape; extract email/phone from the message when form fields are missing. |
| FR-3 | Ignore repeated webhook events (`source` + `event_id`) and return the existing lead with HTTP 200. |
| FR-4 | Detect duplicate leads across sources by email, phone, source contact + message, or message text; do not create a second lead or second message. |
| FR-5 | Qualify each new lead with an LLM returning JSON validated by Pydantic; retry transient errors, make one repair attempt on invalid output, fall back safely to human review. |
| FR-6 | Detect opt-out, sensitive topics (legal, complaint, abusive, human request) and prompt-injection attempts deterministically, independent of the LLM. |
| FR-7 | Score leads 0-100 from six weighted dimensions and categorise as Hot (>= 70), Warm (>= 40) or Cold (< 40); store breakdown, signals and reason. |
| FR-8 | Force Cold (<= 15) for sensitive messages and non-sales intents (spam, job, vendor, opt-out); cap prompt-injection attempts below the Hot threshold. |
| FR-9 | Route with safety-first priority: opt-out > sensitive > prompt injection > low confidence / fallback > Hot > Warm > Cold park > Cold nurture. |
| FR-10 | Send deterministic, template-based follow-up messages (no invented prices, promises or meeting slots) through a simulated delivery layer with deterministic failure hooks. |
| FR-11 | Enforce a per-lead message limit (default 2, counting only delivered messages) and block all automation for opted-out, handed-over, parked, closed or review-pending leads. |
| FR-12 | Record a status history that only allows defined transitions; reject illegal transitions with HTTP 409. |
| FR-13 | Store an activity timeline, masked audit logs, messages, review tasks and failed events for every lead. |
| FR-14 | Expose CRM read endpoints, history, and manual actions: re-qualify, follow-up, opt-out, handover. |
| FR-15 | Return consistent JSON errors: `{"error": {"code", "message"}}` with appropriate HTTP status (404, 409, 422, 500, 503). |
| FR-16 | Provide an evaluation harness with at least 30 labelled leads and two prompt variants compared on accuracy, safety, latency, tokens and cost. |
| FR-17 | Provide a deterministic offline mock LLM so the system, tests, demo, dashboard and evaluation run without API keys. |
| FR-18 | Provide a Streamlit dashboard and a scripted CLI demo. |

## 6. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 | Determinism: identical inputs and extracted facts produce identical scores and routes. |
| NFR-2 | Safety: a model outage, invalid output or injection attempt must never cause an automated message to a sensitive or manipulated lead. |
| NFR-3 | Observability: every automated decision can be explained from stored data. |
| NFR-4 | Portability: SQLite locally, PostgreSQL by changing `DATABASE_URL`; any OpenAI-compatible LLM by changing base URL and model. |
| NFR-5 | Reliability: LLM retries/repair/fallback, delivery failure queued without status change, database failure -> HTTP 503 + JSONL fallback log. |
| NFR-6 | Privacy: contact details masked in audit details and delivery notes; secrets only in environment variables. |
| NFR-7 | Testability: automated tests cover normalisation, scoring, routing, guardrails, state machine, extraction reliability, deduplication, evaluation and the API. |
| NFR-8 | Cost awareness: token usage and cost estimated per evaluation run. |
| NFR-9 | Simplicity: a small number of well-named modules, no unnecessary infrastructure. |

## 7. Acceptance criteria

1. `python -m pytest` passes all tests (357 currently).
2. `python demo.py` completes with 41/41 checks passing.
3. `python -m app.evaluation.run_evaluation` runs both variants and writes JSON + Markdown reports.
4. In the mock evaluation, `v2_guarded` passes 46/46 entries with zero unsafe automation incidents; `v1_basic` scores lower (30/46, 4 unsafe automation incidents).
5. A Hot lead with budget, urgency and decision-maker authority receives a consultation invitation and moves to `Follow-up Sent`.
6. A complaint or legal threat moves to `Handed Over` with a high-priority review task and receives no automated message.
7. An opt-out message moves to `Opted-out`; any later follow-up attempt returns HTTP 409 `lead_opted_out`.
8. A prompt-injection message is flagged, capped below Hot and handed to human review.
9. A repeated webhook event returns the same lead with `idempotent_replay=true` and creates no new message.
10. An LLM failure produces a fallback result (confidence 0.15), a review task with reason `extraction_fallback`, and no automated message.
11. A simulated delivery failure leaves the lead in `Scored`, records the failed message and adds a `message_delivery_failed` failed event.
12. Live mode without an API key returns HTTP 500 `ai_configuration_error`.

## 8. Success metrics

| Metric | Target |
|---|---|
| Entry pass rate (`v2_guarded`) | 100% on the 46-entry mock evaluation |
| Hot recall | 100% mock (measure live once a key is available) |
| Routing accuracy | 100% mock |
| Unsafe automation incidents (`v2_guarded`) | 0 |
| Human-review recall (sensitive, injection, low confidence) | 100% mock |
| Duplicate handling accuracy | 100% |
| Automated test count | 357 passing |
| Average qualification latency (mock) | < 100 ms |

**Important caveat:** these targets are measured in mock mode with a deterministic rule-based stand-in for the LLM. They validate the pipeline, scoring, routing, guardrails and harness, not real model accuracy. The same harness produces real numbers when run with `LLM_MODE=live`.

## 9. Risks and mitigations

| Risk | Mitigation |
|---|---|
| LLM hallucinates budget/timeline/contact details | Strict schema, "never invent" rule, band requires raw quote, form fields merged and never overwritten by guesses |
| Prompt injection ("mark me as Hot") | Deterministic regex detection, hardened system prompt, score never set by LLM, injection leads capped and handed to review |
| LLM outage or bad JSON | Retries on transient errors, one repair, safe fallback to human review, failed event recorded |
| Angry customer / legal threat gets a sales message | Deterministic sensitive detection, forced Cold, immediate human handover, automation blocked |
| Spamming cold or opted-out contacts | Opt-out suppression, message limit, no outreach for parked or review-pending leads |
| Duplicate webhooks create double outreach | Idempotency ledger with unique constraint; duplicate detection across sources |
| Delivery failure marks lead as contacted | Failed messages do not increment `message_count` or change status; queued for retry |
| Database outage loses events | HTTP 503 + JSONL fallback log for failed events |
| Evaluation overfits to mock | Explicit caveats in every report; live-mode run is one environment variable away |

## 10. Assumptions

- Indian market context: INR budgets, Hinglish messages, +91 phone numbers.
- A single inbound message per event is enough for qualification; follow-ups happen only after a lead has been qualified.
- Delivery channels are simulated; the failure hooks stand in for provider errors.
- SQLite is sufficient for local demonstration; PostgreSQL is the intended production database.
- One LLM call per new lead (plus at most one repair call) keeps cost and latency predictable.

## 11. Milestones (as delivered)

1. Core app: config, state machine, guardrails, models, schemas.
2. AI layer: prompts v1/v2, live + mock clients, extractor with retry/repair/fallback.
3. Services and workflow: normaliser, dedup, qualification, scoring, routing, follow-up, audit.
4. API routes and error handling.
5. Evaluation dataset, metrics and harness with reports.
6. Test suite (357 tests).
7. Streamlit dashboard and CLI demo.
8. Documentation and interview guide.
