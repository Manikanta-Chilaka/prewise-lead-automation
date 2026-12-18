# Architecture

## Design principles

1. **One LLM job, deterministic everything else.** The LLM extracts structured facts from one customer message. Scoring, categorisation, routing, messaging and safety are plain Python with fixed rules. The model cannot set a score or category, so prompt-injection text cannot inflate a lead.
2. **Safety is independent of the model.** Deterministic guardrails run before the LLM is called and their flags override model output. A model outage or bad output degrades to "human review", never to an unsafe automated action.
3. **Everything is recorded.** Each lead has an activity timeline, masked audit logs, message records, review tasks and error-queue entries. Failures are never silently dropped.
4. **Boring, portable technology.** FastAPI, Pydantic, SQLAlchemy and SQLite (PostgreSQL-compatible types). No message broker, no vector database, no multi-agent framework.
5. **Testable by construction.** The LLM client is an injectable dependency; the evaluation harness and tests inject mock or scripted clients through `app.dependency_overrides`.

## Component overview

```
                        +-----------------------------+
  Instagram webhook --->|  POST /leads/instagram      |--+
  Website form -------->|  POST /leads/website        |  |
                        +-----------------------------+  |
                                                         v
                        +-----------------------------+
                        |  normalizer.py              |  payload -> NormalizedLead
                        +-----------------------------+
                                                         v
                        +-----------------------------+
                        |  workflow.intake_lead       |
                        |   1. idempotency            |  webhook_events (source, event_id)
                        |   2. duplicate detection    |  email / phone / contact+message / text
                        |   3. store Lead (New)       |
                        +-----------------------------+
                                                         v
                        +-----------------------------+
                        |  workflow.process_lead      |
                        |  qualification.run_qualification
                        |    guardrails (security.py) |
                        |    extractor -> LLMClient   |  mock_client | live OpenAI-compatible
                        |    schema validation        |  retry, one repair, fallback
                        |    merge known fields       |
                        +-----------------------------+
                                                         v
                        +-----------------------------+
                        |  scoring.score_lead         |  0-100 + category + explanation
                        |  routing.decide_routing     |  safety-first priority
                        +-----------------------------+
                                                         v
              +-----------------+------------------+------------------+
              v                 v                  v                  v
        followup.send_      human handover     opt-out status      cold park
        follow_up (sim.)    + ReviewTask       Opted-out           (no outreach)
        limit + hooks       + owner queue
              |                 |                  |                  |
              +-----------------+------------------+------------------+
                                                         v
                        activities + audit_logs + messages + review_tasks + failed_events
```

## Request lifecycle

### 1. Intake (`app/api/routes.py` -> `app/services/normalizer.py`)

- FastAPI validates the payload with Pydantic (`InstagramWebhookPayload` or `WebsiteLeadPayload`).
- The normaliser converts the source-specific payload into a single `NormalizedLead` shape: sanitised message, contact details (extracted from the message when the form fields are missing), declared service/budget, contact preference, payload hash and message fingerprint.
- Website payloads do not require an email/phone field at the schema level because the message text may contain them; normalisation extracts them and raises `NormalizationError` (HTTP 422, `normalization_failed`) if no usable contact remains.
- Instagram contact preference: an explicit request in the message (for example "call me" or "email me") wins; otherwise DM/comment events default to `instagram_dm` and lead-form events stay `unknown`.

### 2. Idempotency and duplicates (`app/services/deduplication.py`)

- **Idempotent replay**: a `(source, event_id)` pair already stored in `webhook_events` returns the existing lead with `duplicate=true, idempotent_replay=true`, HTTP 200, no new qualification or message. A unique constraint on `(source, event_id)` protects against concurrent deliveries.
- **Duplicate lead** (new event id, same person): checked in order - same email, same phone (last 10 digits, so `+91`, spaces and hyphens do not matter), same source contact id + same message text (>= 10 chars), same normalised message text across any source (>= 10 chars). The new event is recorded as `duplicate`, an activity and audit entry are written to the existing lead, and the existing lead is returned with `duplicate=true, idempotent_replay=false`, HTTP 200. No second qualification or message is triggered.

### 3. Processing (`app/services/workflow.py` -> `process_lead`)

1. Deterministic guardrails run first: `check_text_guardrails` detects opt-out, sensitive topics and prompt injection.
2. `run_qualification` builds the prompt request, calls the LLM through the extractor, validates the JSON with Pydantic, merges contact fields already known from the form, and applies guardrail overrides (for example, a deterministic opt-out or sensitive flag always wins over the model's fields).
3. Missing critical info (`contact`, `business_requirement`, `service_required`, `budget`, `timeline`) and up to two clarifying questions are derived deterministically.
4. `score_lead` computes the 0-100 score, category, breakdown, signals and reason (see `scoring_rubric.md`).
5. `decide_routing` picks the action using the safety-first priority order.
6. `_execute_routing_action` performs the action: creates a `ReviewTask` and sets owner/status for handovers, calls `send_follow_up` for Hot/Warm/Cold nurture, or sets `Opted-out` / parks the lead.
7. The lead row is updated (`Scored` -> `Follow-up Sent` or `Handed Over`), and the transaction commits once.

### 4. Follow-up (`app/services/followup.py`)

- Messages are deterministic templates that only use stored facts. They never invent prices, promises or meeting slots; Hot leads are invited to propose time windows and a human confirms the slot.
- Channel selection: explicit preference (with availability) -> email -> SMS -> Instagram DM.
- Delivery is simulated with deterministic failure hooks: `SIMULATE_DELIVERY_FAILURE=true`, an email containing `bounce`/`invalid`/`deliveryfail`, or a phone number ending in `0000`.
- A failed delivery stores the message with status `failed`, does **not** increment `message_count`, does **not** change the lead status, and creates a `FailedEvent` (`message_delivery_failed`). The lead stays in `Scored` so a retry is possible.
- The per-lead limit (`MAX_MESSAGES_PER_LEAD`, default 2) counts only successfully delivered messages; exceeding it raises `MessageLimitError` (409, `message_limit_reached`).

## Data model (`app/models/lead.py`)

| Table | Purpose | Key fields |
|---|---|---|
| `leads` | Central CRM record | `id` (`lead_` + 12 hex), source/contact fields, `original_message`, qualification fields, score fields, flags, `status`, `owner`, `routing_action`, `needs_human_review`, `message_count`, prompt/model provenance |
| `activities` | Human-readable business timeline | `activity_type`, `description`, `details` (JSON) |
| `messages` | Outbound messages (simulated) | `channel`, `message_type`, `body`, `status` (`simulated_sent` / `failed`), `delivery_note` |
| `review_tasks` | Human-review queue | `reason`, `priority`, `status`, `assigned_to`, `resolved_at` |
| `audit_logs` | Technical audit trail with masked contact details | `action`, `actor`, `details` |
| `webhook_events` | Idempotency ledger, unique `(source, event_id)` | `lead_id`, `payload_hash`, `outcome` |
| `failed_events` | Persistent error queue | `event_type`, `payload`, `error_message`, `status` (`pending` / `resolved`) |

Enum-like values are stored as strings and JSON columns hold lists/dicts, so the schema works on SQLite and PostgreSQL without ENUM types. The engine is created lazily from `DATABASE_URL` (`app/models/database.py`), which lets tests and the evaluation harness switch databases with `reset_engine()`.

## Lead status state machine (`app/core/state_machine.py`)

```
New ----------> Qualifying ----------> Scored ----------> Follow-up Sent
 |                  |                    |                     |
 |                  |                    +--> Qualifying       |
 |                  |                    |                     |
 +------------------+--------------------+--> Handed Over <---+
 |                  |                    |        |
 |                  |                    |        v
 |                  |                    |      Closed
 |                  |                    |
 +------------------+--------------------+--> Opted-out
 |                                       |
 +--> Closed                             +--> (terminal: no further transitions)
```

Allowed transitions:

| From | To |
|---|---|
| `New` | `Qualifying`, `Handed Over`, `Opted-out`, `Closed` |
| `Qualifying` | `Scored`, `Handed Over`, `Opted-out`, `Closed` |
| `Scored` | `Qualifying` (re-qualify), `Follow-up Sent`, `Handed Over`, `Opted-out`, `Closed` |
| `Follow-up Sent` | `Handed Over`, `Opted-out`, `Closed` |
| `Handed Over` | `Closed`, `Opted-out` |
| `Closed` | `Opted-out` |
| `Opted-out` | none (terminal) |

`apply_status(lead, target)` raises `InvalidTransitionError` (409, `invalid_status_transition`) for any other transition. Opt-out is sticky: once a lead is `Opted-out`, automated messages are permanently blocked (`OptOutViolationError`, 409, `lead_opted_out`).

## AI layer

- `app/ai/prompts.py` - versioned prompts. `v1_basic` is a short naive baseline; `v2_guarded` is the production prompt with security rules, explicit enums/bands, Hinglish guidance and a definition of confidence. The JSON schema is identical for both, so comparisons are fair. The user message wraps customer text between `<<<CUSTOMER_MESSAGE ... CUSTOMER_MESSAGE>>>` markers and escapes the marker inside the text.
- `app/ai/client.py` - `LLMClient` interface (`generate`, `repair`), `LLMResponse`, `LLMUsage`, token estimation and cost calculation, and `OpenAIClient` for any OpenAI-compatible endpoint (NVIDIA NIM by default). `build_ai_client(settings)` returns the mock or live client; live mode without a key raises `AIConfigurationError`.
- `app/ai/mock_client.py` - deterministic, variant-aware stand-in used for offline runs. It applies regex heuristics (`app/ai/heuristics.py`) and returns JSON in the same schema. It is explicitly labelled as not an LLM in every report.
- `app/ai/extractor.py` - the reliability core:
  1. Call `generate` with retries on `LLMTransientError` (exponential backoff, default 2 retries). Permanent errors are not retried.
  2. Parse JSON tolerantly (code fences, prose around the object) and validate with `QualificationResult` (Pydantic).
  3. On invalid output, make **one** repair call that includes the validation error and the previous output.
  4. If anything still fails, return an `ExtractionOutcome` with `used_fallback=True`, an empty result and `confidence=0.15`. The extractor never raises for LLM/network problems; the router sends fallback leads to human review (`extraction_fallback`).

## Scoring and routing

Summarised here; full detail in `scoring_rubric.md`.

- Weights: budget fit 25, requirement clarity 20, timeline urgency 20, decision authority 15, business relevance 10, customer intent 10.
- Thresholds: Hot >= 70, Warm >= 40, otherwise Cold (configurable via `HOT_THRESHOLD` / `WARM_THRESHOLD`).
- Overrides: sensitive -> Cold (<= 15); non-sales intent (spam / job / vendor / opt-out) -> Cold (<= 15); prompt injection -> capped at `hot_threshold - 1`.
- Routing priority (first match wins):
  1. Opt-out -> `opt_out` (status `Opted-out`)
  2. Sensitive -> `handover_sensitive` (high priority, `human_support_queue`)
  3. Prompt injection -> `handover_suspicious` (medium, `human_review_queue`)
  4. Fallback or confidence < 0.55 -> `handover_low_confidence` (medium, `human_review_queue`)
  5. Hot -> `hot_consultation`
  6. Warm -> `warm_followup`
  7. Cold with spam/job/vendor intent -> `cold_park`
  8. Cold otherwise -> `cold_nurture`

## Reliability design

| Failure | Behaviour |
|---|---|
| LLM transient error (timeout, rate limit, 5xx) | Retried up to `LLM_MAX_RETRIES` with exponential backoff |
| LLM permanent error (auth, bad request) | No retry; safe fallback; lead handed to human review |
| Invalid / unparseable model output | One repair attempt; if still invalid, safe fallback |
| LLM fallback | Empty result, confidence 0.15, `extraction_fallback_used=true`, review task `extraction_fallback`, activity `qualification_fallback`, audit `llm_fallback_used`, failed event `llm_extraction_failed` |
| Live mode without API key | `AIConfigurationError` -> HTTP 500 `ai_configuration_error` |
| Message delivery failure | Message stored as `failed`, failed event queued, lead stays `Scored`, no status change, `message_count` unchanged |
| Database error during a request | Transaction rolled back, failure appended to the JSONL fallback log, HTTP 503 `database_unavailable` |
| Duplicate / replayed webhook | No second lead, no second message; existing lead returned |
| Illegal status transition | HTTP 409 `invalid_status_transition` |

## Security design

- **Prompt injection defence in layers**: (1) deterministic regex detection before the LLM; (2) `v2_guarded` system prompt treats the message as data, forbids following embedded instructions and sets `prompt_injection_detected`; (3) the LLM cannot set score/category anyway; (4) injection leads are capped below Hot and handed to human review with no automated message; (5) customer text is wrapped in delimiters and the delimiter string is escaped inside the message.
- **Deterministic guardrails** (`app/core/security.py`): opt-out patterns in English and Hinglish, sensitive-topic patterns ordered legal > complaint > abusive > human request, and injection patterns. Guardrail flags override model output during qualification.
- **Input hygiene**: control characters stripped, whitespace normalised, messages truncated to 4000 characters before storage or prompting.
- **PII masking**: emails and phone numbers are masked (`r***@domain`, `********33`) in audit details and delivery notes.
- **Opt-out is permanent**: stored on the lead and enforced in `ensure_automation_allowed` for both automatic and manual follow-ups.
- **No secrets in code**: configuration comes from environment variables; `.env` is git-ignored.

## Extending the system

- **New lead source**: add a Pydantic payload schema, a normaliser adapter returning `NormalizedLead`, and a route calling `intake_lead`. Everything downstream is source-agnostic.
- **Different LLM provider**: change `LLM_BASE_URL` and `LLM_MODEL`; any OpenAI-compatible Chat Completions API works.
- **PostgreSQL/Supabase**: change `DATABASE_URL`; the models use portable column types only.
- **Real messaging**: replace `simulate_delivery` with real email/SMS/Instagram adapters while keeping the `DeliveryResult` contract and failure handling.
- **Async processing**: `intake_lead` is a single synchronous unit today; it can be moved behind a task queue without changing the services.
