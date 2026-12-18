# Module Guide

A file-by-file tour of the codebase for reviewers. Read in this order if you have 20 minutes: `workflow.py` -> `scoring.py` -> `routing.py` -> `extractor.py` -> `security.py`.

## Entry points

| File | What it does |
|---|---|
| `app/main.py` | `create_app()` builds the FastAPI app, registers CORS, the router and the `AppError` exception handler; `lifespan` calls `init_db()`. `app` is the module-level instance used by uvicorn and TestClient. |
| `demo.py` | Scripted 11-scenario CLI demo running the real app in-process against `data/demo_leads.db`; prints results and 41 checks. |
| `dashboard.py` | Streamlit dashboard using the FastAPI app through `TestClient`: pipeline overview, lead detail with actions, evaluation report tab, sidebar lead simulator. |
| `app/evaluation/run_evaluation.py` | Evaluation CLI and library: replays the dataset per prompt variant, computes metrics, writes JSON + Markdown reports. Run with `python -m app.evaluation.run_evaluation`. |

## Configuration and core

| File | What it does |
|---|---|
| `app/config.py` | `Settings` (pydantic-settings) for database, LLM, prompt version, thresholds, message limit, delivery simulation, CORS. `get_settings()` is `lru_cache`d; tests call `get_settings.cache_clear()` after changing env vars. |
| `app/core/exceptions.py` | `AppError` (status code + stable `error_code`) and subclasses: `LeadNotFoundError` (404), `InvalidTransitionError` (409), `OptOutViolationError` (409), `AutomationBlockedError` (409), `MessageLimitError` (409), `NormalizationError` (422), `AIConfigurationError` (500), `DatabaseUnavailableError` (503). LLM exceptions: `LLMError`, `LLMTransientError`, `LLMPermanentError`, `LLMOutputError`. |
| `app/core/state_machine.py` | `LeadStatus` enum, `ALLOWED_TRANSITIONS`, `apply_status(lead, target)`, `is_terminal()`. Illegal transitions raise `InvalidTransitionError`. |
| `app/core/security.py` | Deterministic guardrails: opt-out patterns (English + Hinglish), sensitive patterns (legal > complaint > abusive > human_request), prompt-injection patterns, `sanitize_message`, `check_text_guardrails` returning `TextGuardrailResult`, and PII masking (`mask_email`, `mask_phone`, `mask_pii`). |

## Data layer

| File | What it does |
|---|---|
| `app/models/database.py` | Lazy SQLAlchemy engine and session factory bound to `DATABASE_URL`; SQLite `check_same_thread=False`; creates the parent folder for file databases; `get_db()` FastAPI dependency; `init_db()` creates tables; `reset_engine()` for tests/harness. |
| `app/models/lead.py` | ORM models: `Lead`, `Activity`, `Message`, `ReviewTask`, `AuditLog`, `WebhookEvent` (unique `(source, event_id)`), `FailedEvent`. Portable column types only; JSON columns for lists/dicts; UTC timestamps. |
| `app/schemas/qualification.py` | Enums (`ServiceType`, `BudgetBand`, `TimelineBand`, `AuthorityLevel`, `ContactPreference`, `Intent`), `QualificationResult` with validators and consistency rules, `empty_qualification_result(confidence)`. |
| `app/schemas/lead.py` | Inbound payloads (`InstagramWebhookPayload`, `WebsiteLeadPayload`), `NormalizedLead`, API response models (`LeadSummary`, `LeadDetail`, `IntakeResponse`, `HistoryResponse`, `FollowUpResponse`, `HealthResponse`, ...). |

## AI layer

| File | What it does |
|---|---|
| `app/ai/prompts.py` | `PROMPT_VARIANTS` (`v1_basic`, `v2_guarded`), `QualificationRequest`, `PromptTemplate` (`build_messages`, `build_repair_messages`, delimiter escaping), `get_prompt(version)`, `REPAIR_INSTRUCTIONS`. |
| `app/ai/client.py` | `LLMUsage`, `LLMResponse`, abstract `LLMClient` (`generate`, `repair`), `OpenAICompatibleClient` (error mapping to transient/permanent, JSON mode with fallback, usage extraction), `build_ai_client(settings)`, `estimate_tokens`. |
| `app/ai/mock_client.py` | `MockLLMClient(prompt_version)`: deterministic, variant-aware stand-in returning schema-valid JSON with estimated token usage. v1 emulates a naive prompt; v2 emulates the hardened prompt. Explicitly not an LLM. |
| `app/ai/heuristics.py` | Regex extractors used by the mock: service, budget and band, timeline and band, authority, contact preference, email, phone, name, company, location, requirement summary, guarded signals (`extract_signals_guarded`), `normalize_phone`, `phone_match_key`. |
| `app/ai/extractor.py` | `ExtractionOutcome`, `parse_json_object` (tolerates fences/prose), `validate_qualification_output`, `_call_with_retry` (backoff; attaches attempt count to exhausted errors), `extract_qualification` (generate -> validate -> one repair -> fallback), `FALLBACK_CONFIDENCE = 0.15`. |

## Services

| File | What it does |
|---|---|
| `app/services/normalizer.py` | `normalize_instagram_payload`, `normalize_website_payload` -> `NormalizedLead`; contact extraction from message text; contact preference resolution; `message_fingerprint`, `payload_hash`, `parse_timestamp`, `parse_contact_preference`. |
| `app/services/deduplication.py` | `find_processed_event` (idempotency) and `find_duplicate_lead` (email -> phone -> source contact + message -> message text), returning `DuplicateMatch(lead, reason)`. |
| `app/services/qualification.py` | `run_qualification`: calls the extractor, merges known fields, applies guardrail overrides, computes `missing_critical_info` and `clarifying_questions`, returns `QualificationOutcome` (outcome + guardrails + signals). |
| `app/services/scoring.py` | `ScoringWeights`, `ScoringConfig`, `ScoreResult`, `score_lead` with six dimension scorers, overrides (sensitive, non-sales, injection cap) and `_build_reason`. |
| `app/services/routing.py` | `RoutingAction`, `RoutingDecision`, `decide_routing` implementing the safety-first priority order. |
| `app/services/followup.py` | Message templates (hot consultation invite, warm follow-up, cold nurture), `choose_channel`, `simulate_delivery` with deterministic failure hooks, `ensure_automation_allowed`, `send_follow_up` (records message, updates status/count on success, queues failed events on failure). |
| `app/services/audit.py` | `record_activity`, `record_audit` (masks contact-like values in details), `record_failed_event`, `append_failed_event_fallback` (JSONL when the database is unavailable). |
| `app/services/workflow.py` | Orchestration: `intake_lead` (idempotency, dedup, store, process), `process_lead` (guardrails, qualification, scoring, routing, action execution, status updates), `requalify_lead`, `mark_lead_opted_out`, `hand_over_lead`, `build_normalized_from_lead`, `new_lead_id`. |

## API

| File | What it does |
|---|---|
| `app/api/routes.py` | `get_ai_client` dependency (overridable), `db_error_guard` (rollback + JSONL + 503), `_get_lead_or_404`, `_intake_response`, and the endpoints: health, intake (instagram/website), lead list/detail/history, and actions (qualify, follow-up, opt-out, handover). |

## Evaluation

| File | What it does |
|---|---|
| `app/evaluation/dataset.json` | 46 labelled entries: 41 new leads (hot 7, warm 7, cold 7, ambiguous 6, adversarial 8, noisy 6) and 5 duplicate/replay cases. Each entry has `id`, `group`, `endpoint`, `mode`, `payload`, `expected`, `description`. |
| `app/evaluation/metrics.py` | Pure-Python `confusion_matrix`, `classification_metrics` (accuracy, per-class precision/recall/F1/support, macro F1), `percentile`, `latency_stats`, `ratio`. |
| `app/evaluation/run_evaluation.py` | `UsageTrackingClient` wrapper, `_check_new_entry`, `_check_duplicate_entry`, `_run_variant`, `run_evaluation(variants, dataset_path, output_dir, write_reports, verbose)`, `render_markdown`, `main` CLI. Saves/restores environment and settings; temp SQLite database per variant. |
| `app/evaluation/reports/` | Generated `evaluation_mock.json` and `evaluation_mock.md`. |

## Tests (357)

| File | Coverage |
|---|---|
| `tests/conftest.py`, `tests/helpers.py` | `app_env` fixture (temp SQLite, mock mode, backoff 0, cleared caches, fresh engine + tables), `app`, `client` (TestClient with lifespan), payload factories. |
| `tests/test_normalizer.py` | Payload normalisation for both sources, contact extraction from message, contact preference, hashing, timestamp parsing, validation errors. |
| `tests/test_state_machine.py` | Allowed/illegal transitions, terminal opt-out, `apply_status` updates `updated_at`. |
| `tests/test_guardrails.py` | Opt-out (English/Hinglish), sensitive types and priority, injection patterns, sanitisation, PII masking. |
| `tests/test_scoring.py` | Dimension scoring, thresholds, overrides (sensitive, non-sales, injection cap), reason text, breakdown sums. |
| `tests/test_routing.py` | Priority order, owners, review reasons/priorities, threshold configuration. |
| `tests/test_qualification.py` | Heuristic extractors (service, budget, timeline, authority, names), mock client variants, extractor pipeline (retry, repair, fallback, attempts), `run_qualification` merging and guardrail overrides. |
| `tests/test_deduplication.py` | Idempotent replay, duplicates by email/phone/contact+message/text, cross-source duplicates, no second message, event ledger. |
| `tests/test_reliability.py` | LLM retry/repair/fallback with scripted clients, fallback review task + failed event, DB error -> 503 + JSONL, live mode without key -> `AIConfigurationError` / 500, global delivery failure flag. |
| `tests/test_api.py` | End-to-end API flows: hot/warm/cold leads, opt-out, sensitive, injection, duplicates, follow-up limits and delivery failures, manual actions, error envelopes, health. |
| `tests/test_evaluation.py` | Dataset integrity (counts, unique ids, duplicate references), metrics unit tests, `run_evaluation` for v2 (perfect, 39 calls), environment restoration, v1 weaker than v2, `render_markdown`. |

## Running things

```powershell
python -m pytest -q                                  # 357 tests
python demo.py                                       # 41 demo checks
python -m app.evaluation.run_evaluation              # writes JSON + MD reports
python -m app.evaluation.run_evaluation --variants v2_guarded
streamlit run dashboard.py                           # dashboard
uvicorn app.main:app --reload                        # API on :8000, docs at /docs
```
