# Mini PRD - AI Lead Automation for Prewise

## 1. Problem and goal

Prewise receives enquiries from Instagram (DMs, comments, lead forms) and its website contact form. Each enquiry is read manually, qualified inconsistently and followed up late. Slow handling loses Hot leads; generic automation risks spamming cold contacts, mishandling complaints and falling for prompt-injection tricks.

**Goal:** a working, explainable pipeline that captures leads from both sources, uses an LLM only to extract structured qualification facts, scores and routes with deterministic auditable rules, sends sensitive or uncertain leads to a human instead of automating, and records everything for audit.

## 2. Users

| Persona | Needs |
|---|---|
| Sales team | Prioritised Hot/Warm leads, a reason behind every score, no duplicates |
| Support team | Complaints, legal threats and explicit human requests routed immediately with context |
| Operations / founder | Hot recall, routing accuracy, unsafe-automation rate, cost and latency, tunable scoring |
| Developer / reviewer | Simple architecture, tests, evaluation evidence, easy LLM provider swap |

## 3. Scope

**In scope:** Instagram and website webhook intake, normalisation, idempotency and duplicate detection, LLM qualification with retry/repair/fallback, deterministic guardrails, scoring, safety-first routing, templated follow-ups via simulated delivery, state machine, audit trail, review tasks, evaluation harness, dashboard, CLI demo.

**Out of scope:** real Instagram/email/SMS delivery, authentication and multi-tenancy, a production CRM UI, multi-agent frameworks, vector databases, brokers, microservices, model fine-tuning.

## 4. Functional requirements

| ID | Requirement |
|---|---|
| FR-1 | `POST /leads/instagram` and `POST /leads/website` normalise both sources into one lead shape and extract email/phone from the message when form fields are missing. |
| FR-2 | Repeated webhook events (`source` + `event_id`) return the existing lead with HTTP 200; duplicates (email, phone, contact+message, message text) create no second lead or message. |
| FR-3 | Qualify with LLM-returned, Pydantic-validated JSON; retry transient errors, one repair attempt on invalid output, safe fallback (confidence 0.15) to human review. |
| FR-4 | Detect opt-out, sensitive topics (legal, complaint, abusive, human request) and prompt injection deterministically, independent of the LLM. |
| FR-5 | Score 0-100 across six weighted dimensions; Hot >= 70, Warm >= 40, Cold < 40; store breakdown, signals and reason. Sensitive and non-sales intents forced Cold (<= 15); injection capped below Hot. |
| FR-6 | Route safety-first: opt-out > sensitive > prompt injection > low confidence/fallback > Hot > Warm > Cold park > Cold nurture. |
| FR-7 | Send deterministic template follow-ups with simulated delivery; per-lead limit (default 2, delivered messages only); block automation for opted-out, handed-over, parked, closed and review-pending leads. |
| FR-8 | Enforce a status state machine (illegal transitions -> HTTP 409); store activity timeline, masked audit logs, messages, review tasks and failed events. |
| FR-9 | CRM read endpoints, history, and manual actions (re-qualify, follow-up, opt-out, handover) with a consistent `{"error":{"code","message"}}` envelope (404/409/422/500/503). |
| FR-10 | Evaluation harness over 46 labelled leads comparing prompt variants (`v1_basic`, `v2_guarded`) on accuracy, safety, latency, tokens and cost; deterministic offline mock mode; dashboard and CLI demo. |

## 5. Non-functional requirements

Deterministic (same facts -> same score and route); safe (a model outage, bad output or injection never triggers an automated message to a sensitive or manipulated lead); observable (every decision explainable from stored data); portable (SQLite locally, PostgreSQL via `DATABASE_URL`, any OpenAI-compatible LLM); reliable (retries/repair/fallback, delivery failure queued without status change, DB failure -> HTTP 503 + JSONL fallback log); private (PII masked in audit details, secrets only in environment variables); testable (357 tests); cost-aware (tokens and cost reported); simple.

## 6. Acceptance criteria and success metrics

- `python -m pytest` passes (357 tests); `python demo.py` passes 41/41 checks; `python -m app.evaluation.run_evaluation` writes JSON + Markdown reports for both prompt variants.
- Mock evaluation: `v2_guarded` passes 46/46 entries with 0 unsafe automation incidents (`v1_basic`: 30/46, 4 unsafe incidents).
- A Hot lead gets a consultation invitation (`Follow-up Sent`); a complaint/legal threat moves to `Handed Over` with a high-priority review and no message; an opt-out moves to `Opted-out` and later follow-ups return HTTP 409 `lead_opted_out`.
- A prompt-injection message is flagged, capped below Hot and handed to human review.
- A repeated event returns `idempotent_replay=true`; LLM failure yields review reason `extraction_fallback`; delivery failure leaves the lead `Scored`; live mode without a key returns HTTP 500 `ai_configuration_error`.

**Metrics (mock targets):** entry pass rate 100%, Hot recall 100%, routing accuracy 100%, human-review recall 100%, duplicate handling 100%, unsafe automation incidents 0, average qualification latency < 100 ms. These validate the pipeline, scoring, routing, guardrails and harness using a deterministic stand-in - they are not evidence of real LLM accuracy. The same harness gives real numbers with `LLM_MODE=live`.

## 7. Risks and mitigations

| Risk | Mitigation |
|---|---|
| LLM invents budget/timeline/contact | Strict schema, "never invent" rule, bands need a raw quote, form fields never overwritten by guesses |
| Prompt injection ("mark me Hot") | Regex detection, hardened prompt, LLM never sets the score, cap + human review |
| LLM outage or bad JSON | Retries, one repair, safe fallback, failed event recorded |
| Angry customer or legal threat gets a sales message | Deterministic sensitive detection, forced Cold, immediate handover, automation blocked |
| Spamming cold or opted-out contacts | Opt-out suppression, message limit, no outreach for parked or review-pending leads |
| Duplicate webhooks cause double outreach | Idempotency ledger with unique constraint, cross-source duplicate detection |
| Delivery failure marks lead as contacted | Failed messages do not increment `message_count` or change status |
| Database outage loses events | HTTP 503 + JSONL fallback log |
| Evaluation overfits to mock | Caveat in every report; live run is one environment variable away |

## 8. Assumptions

Indian market context (INR budgets, Hinglish, +91 numbers); one message per event is enough to qualify; delivery is simulated; SQLite locally, PostgreSQL in production; one LLM call per new lead (plus at most one repair) keeps cost and latency predictable.
