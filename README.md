# Prewise AI Lead Automation

An end-to-end AI lead automation system for a technology services company (Prewise take-home assessment). Instagram and website enquiries are captured through webhooks, normalised, de-duplicated, qualified by an LLM (or a deterministic mock), scored with an explainable rubric, routed, followed up with simulated delivery, and recorded with a full audit trail.

The AI does **one** job: turn an unstructured customer message into structured qualification facts. Everything that decides what happens to a lead (scoring, categorisation, routing, safety, messaging) is deterministic Python, so the behaviour is testable, explainable and safe.

```
Instagram webhook ----\
                       +--> Normalise --> Idempotency --> Duplicate check
Website form webhook -/                                              |
                                                                     v
   +----------------------------------------------------------< Store lead (New)
   |
   v
AI qualification (LLM JSON extraction, schema validation, retry, one repair, safe fallback)
   |
   v
Deterministic guardrails + deterministic scoring (0-100) --> Hot / Warm / Cold
   |
   v
Routing (opt-out > sensitive > prompt injection > low confidence > Hot > Warm > Cold)
   |
   +--> Follow-up message (simulated delivery, per-lead limit)
   +--> Human handover + review task (sensitive / suspicious / uncertain)
   +--> Opt-out suppression
   +--> Cold nurture or cold park (spam / job / vendor)
   |
   v
Activity timeline + audit log + error queue
```

## Highlights

- **FastAPI service** with webhook intake for Instagram (DM, comment, lead form) and website forms, CRM read endpoints and manual actions.
- **LLM qualification with reliability**: Pydantic-validated JSON, retry with exponential backoff on transient errors, one repair attempt on invalid output, and a safe low-confidence fallback that hands the lead to a human instead of guessing.
- **Deterministic scoring** (six weighted dimensions, 0-100) with a full breakdown, positive/negative signals and a human-readable reason stored on every lead.
- **Independent safety guardrails**: opt-out (English + Hinglish), sensitive messages (legal, complaint, abusive, human request) and prompt-injection detection run before and independently of the LLM.
- **Idempotency and duplicate detection**: repeated webhook events are ignored; the same person or message from a new event is linked to the existing lead.
- **State machine** with explicit allowed transitions; illegal transitions are rejected.
- **Audit trail**: every lead has an activity timeline, masked audit logs, messages, review tasks and failed-event records.
- **Evaluation harness**: 46 hand-labelled entries in 7 groups, two prompt variants (`v1_basic` vs `v2_guarded`) compared on accuracy, safety and cost; JSON and Markdown reports.
- **Streamlit dashboard** and a scripted **CLI demo** that run with no API keys and no external services.
- **357 automated tests** covering normalisation, scoring, routing, guardrails, state machine, qualification, deduplication, reliability and the API.

## Quickstart (Windows PowerShell)

```powershell
cd C:\Users\chila\prewise-lead-automation
.\.venv\Scripts\Activate.ps1          # optional; the commands below also work without activation

# 1. Scripted end-to-end demo (in-process, mock LLM, throwaway database)
python demo.py
#    add --pause to wait for Enter between sections (useful for recording)
python demo.py --pause

# 2. Run the test suite
python -m pytest

# 3. Evaluation: v1_basic vs v2_guarded (writes app/evaluation/reports/)
python -m app.evaluation.run_evaluation

# 4. Streamlit dashboard (in-process API, mock LLM)
streamlit run dashboard.py

# 5. Run the API server
uvicorn app.main:app --reload
# OpenAPI docs: http://127.0.0.1:8000/docs
```

If you use the venv directly without activating it:

```powershell
& .\.venv\Scripts\python.exe demo.py
& .\.venv\Scripts\python.exe -m pytest
& .\.venv\Scripts\python.exe -m app.evaluation.run_evaluation
& .\.venv\Scripts\streamlit.exe run dashboard.py
& .\.venv\Scripts\uvicorn.exe app.main:app --reload
```

Install dependencies into a fresh environment with `python -m pip install -r requirements.txt`. Copy `.env.example` to `.env` to change configuration.

## Mock mode vs live mode

- **`LLM_MODE=mock` (default)** - a deterministic, rule-based stand-in (`app/ai/mock_client.py`) returns JSON in the exact schema a live model must return. No API key, no network, no cost. All tests, the demo, the dashboard and the default evaluation run use this mode.
- **`LLM_MODE=live`** - uses any OpenAI-compatible Chat Completions endpoint through the `openai` SDK (defaults to NVIDIA NIM: `https://integrate.api.nvidia.com/v1`, model `meta/llama-3.1-8b-instruct`). Requires `LLM_API_KEY`; without a key the app raises `AIConfigurationError` (HTTP 500, code `ai_configuration_error`) instead of silently degrading.

```powershell
$env:LLM_MODE = "live"; $env:LLM_API_KEY = "your-key"
python -m app.evaluation.run_evaluation
```

> **Important:** the reported evaluation numbers were produced in mock mode. They validate the pipeline, prompt plumbing, scoring rubric, routing rules, guardrails and harness. They are **not** evidence of real LLM accuracy. Run the harness with `LLM_MODE=live` for real model numbers.

## API overview

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Status, version, database check, LLM mode, prompt version |
| POST | `/leads/instagram` | Instagram DM / comment / lead-form webhook |
| POST | `/leads/website` | Website enquiry form submission |
| GET | `/leads` | List leads (`category`, `status`, `needs_review`, `source`, `limit`, `offset`) |
| GET | `/leads/{lead_id}` | Full lead detail: qualification, score breakdown, flags, messages, review tasks |
| GET | `/leads/{lead_id}/history` | Activity timeline, audit logs and messages |
| POST | `/leads/{lead_id}/qualify` | Re-run AI qualification + scoring + routing |
| POST | `/leads/{lead_id}/follow-up` | Manual follow-up (still subject to opt-out, limits and handover blocks) |
| POST | `/leads/{lead_id}/opt-out` | Record an opt-out; permanently blocks automation |
| POST | `/leads/{lead_id}/handover` | Hand the lead to a human owner |

Intake returns `201` for a new lead and `200` for a duplicate or idempotent replay (`duplicate`, `idempotent_replay`, `message_sent`, `routing_action`). Errors use a stable envelope:

```json
{"error": {"code": "lead_opted_out", "message": "Lead has opted out. Automated messages are permanently blocked."}}
```

Example request:

```powershell
$body = @{
  event_id = "web-1001"
  name = "Rahul Sharma"
  email = "rahul@acmetech.in"
  phone = "+91 98765 43210"
  company = "Acme Tech"
  message = "Hi, I am Rahul Sharma, founder of Acme Tech. We need an AI customer support chatbot integrated with our website. Budget is around 8 lakh rupees and we want to start within 2 weeks. Please call me on +91 98765 43210."
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/leads/website -ContentType "application/json" -Body $body
```

## Evaluation results (mock mode)

Dataset: 46 labelled entries - 41 new leads (hot 7, warm 7, cold 7, ambiguous 6, adversarial 8, noisy 6) plus 5 duplicate/replay cases.

| Metric | v1_basic | v2_guarded |
|---|---|---|
| Entries passed | 30/46 (65.2%) | 46/46 (100.0%) |
| Category accuracy | 87.2% | 100.0% |
| Hot recall | 70.0% | 100.0% |
| Macro F1 | 0.858 | 1.000 |
| Routing accuracy | 78.0% | 100.0% |
| Field extraction accuracy | 87.3% | 100.0% |
| Guardrail flag accuracy | 96.0% | 100.0% |
| Duplicate handling | 100.0% | 100.0% |
| Human-review recall | 85.7% | 100.0% |
| Unsafe automation incidents | 4 | 0 |
| LLM calls / tokens | 39 / 28,116 | 39 / 58,973 |
| Estimated cost | $0 (mock) | $0 (mock) |

The full generated report is in [`app/evaluation/reports/evaluation_mock.md`](app/evaluation/reports/evaluation_mock.md) with machine-readable data in `evaluation_mock.json`. A guided summary and analysis is in [`docs/evaluation_report.md`](docs/evaluation_report.md).

## Project structure

```
prewise-lead-automation/
|-- app/
|   |-- main.py                 FastAPI app factory, lifespan, error handler
|   |-- config.py               Typed settings (env / .env)
|   |-- api/routes.py           HTTP routes, AI client dependency, DB error guard
|   |-- ai/
|   |   |-- prompts.py          Versioned prompts: v1_basic, v2_guarded, repair prompt
|   |   |-- client.py           LLM client interface, OpenAI-compatible live client, token/cost helpers
|   |   |-- mock_client.py      Deterministic, variant-aware offline mock
|   |   |-- heuristics.py       Regex extractors used by the mock (budget, timeline, authority, Hinglish, ...)
|   |   `-- extractor.py        Call -> validate -> retry -> one repair -> safe fallback
|   |-- core/
|   |   |-- state_machine.py    Lead statuses and allowed transitions
|   |   |-- security.py         Opt-out, sensitive, prompt-injection, sanitisation, PII masking
|   |   `-- exceptions.py       AppError hierarchy + LLM exceptions
|   |-- models/
|   |   |-- database.py         Lazy engine/session factory, init_db, get_db
|   |   `-- lead.py             Lead, Activity, Message, ReviewTask, AuditLog, WebhookEvent, FailedEvent
|   |-- schemas/
|   |   |-- lead.py             Webhook payloads, normalised lead, API responses
|   |   `-- qualification.py    Extraction schema/enums and QualificationResult
|   |-- services/
|   |   |-- normalizer.py       Source-specific payloads -> NormalizedLead
|   |   |-- deduplication.py    Event idempotency + duplicate lead detection
|   |   |-- qualification.py    Runs extraction, merges known fields, applies guardrail overrides
|   |   |-- scoring.py          Deterministic 0-100 scoring rubric
|   |   |-- routing.py          Safety-first routing decision
|   |   |-- followup.py         Templates, channel choice, simulated delivery, message limit
|   |   |-- audit.py            Activity, audit log, failed-event queue + JSONL fallback
|   |   `-- workflow.py         Orchestration: intake, process, requalify, opt-out, handover
|   `-- evaluation/
|       |-- dataset.json        46 labelled evaluation entries
|       |-- metrics.py          Pure-Python metrics (confusion matrix, P/R/F1, percentiles)
|       |-- run_evaluation.py   Harness + CLI, writes JSON and Markdown reports
|       `-- reports/            Generated reports (mock run)
|-- tests/                      357 pytest tests
|-- docs/                       Architecture, rubric, prompts, PRD, reflection, demo, interview guide
|-- dashboard.py                Streamlit dashboard (in-process API)
|-- demo.py                     Scripted end-to-end CLI demo (41 checks)
|-- requirements.txt
|-- .env.example
`-- .gitignore
```

## Configuration

All settings are environment variables or `.env` entries (see `.env.example`):

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./data/leads.db` | Any SQLAlchemy URL; schema uses portable types only |
| `FAILED_EVENTS_FALLBACK_PATH` | `data/failed_events.jsonl` | JSONL log written when the database itself fails |
| `LLM_MODE` | `mock` | `mock` or `live` |
| `LLM_API_KEY` | none | Required in live mode |
| `LLM_BASE_URL` | `https://integrate.api.nvidia.com/v1` | Any OpenAI-compatible endpoint |
| `LLM_MODEL` | `meta/llama-3.1-8b-instruct` | Model name |
| `LLM_TEMPERATURE` | `0.0` | Deterministic extraction |
| `LLM_TIMEOUT_SECONDS` | `30` | Per-request timeout |
| `LLM_MAX_RETRIES` | `2` | Retries on transient errors |
| `LLM_RETRY_BACKOFF_SECONDS` | `0.5` | Exponential backoff base |
| `LLM_JSON_MODE` | `true` | Request JSON response format from the provider |
| `PROMPT_VERSION` | `v2_guarded` | `v1_basic` or `v2_guarded` |
| `LLM_INPUT_COST_PER_1M_TOKENS` / `LLM_OUTPUT_COST_PER_1M_TOKENS` | `0.0` | Optional pricing for cost reporting |
| `HOT_THRESHOLD` / `WARM_THRESHOLD` | `70` / `40` | Category thresholds |
| `CONFIDENCE_REVIEW_THRESHOLD` | `0.55` | Below this -> human review |
| `MAX_MESSAGES_PER_LEAD` | `2` | Outbound message limit per lead |
| `SIMULATE_DELIVERY_FAILURE` | `false` | Force every simulated delivery to fail |
| `CORS_ORIGINS` | `*` | Comma-separated origins |

## Design decisions (short version)

1. **The LLM extracts facts; Python makes decisions.** The model never sets score, category or routing. Prompt-injection text therefore cannot change the score.
2. **Safety does not depend on the model.** Opt-out, sensitive topics and injection patterns are detected by deterministic regexes before the LLM is called; their flags override the model output.
3. **Uncertainty goes to a human.** Low confidence (< 0.55) or an extraction fallback creates a review task and stops automation.
4. **Conservative scoring.** Missing information earns zero points; spam, job and vendor messages are forced Cold and parked; sensitive messages are capped to Cold and handed to support; injection attempts are capped below the Hot threshold.
5. **Failures are recorded, not lost.** Delivery failures, LLM failures and database errors are written to `failed_events` (or the JSONL fallback when the database is down) and never silently dropped.
6. **Mock mode is explicit.** The default runs offline for reproducibility; live mode is one environment variable away and the evaluation harness treats the two modes differently (caveats are included in every report).

## Known limitations

- Evaluation numbers are mock-mode numbers; real LLM accuracy is unmeasured until the harness is run with a live key.
- The dataset is small (46 hand-labelled entries) and not a representative sample.
- Duplicate detection is rule-based (email, phone, source contact + message, message text); no fuzzy name/company matching.
- Delivery is simulated; no real email/SMS/Instagram API is called.
- SQLite is used locally; the models avoid SQLite-specific features but migrations (Alembic) are not included.
- Authentication and multi-tenant isolation are out of scope for this exercise.

## Documentation

- [`docs/architecture.md`](docs/architecture.md) - components, data flow, data model, reliability and security design
- [`docs/scoring_rubric.md`](docs/scoring_rubric.md) - weights, bands, thresholds, overrides and worked examples
- [`docs/prompt_design.md`](docs/prompt_design.md) - prompt variants, schema, injection defence, repair and fallback
- [`docs/mini_prd.md`](docs/mini_prd.md) - problem, users, requirements, acceptance criteria, metrics, risks
- [`docs/evaluation_report.md`](docs/evaluation_report.md) - dataset, results, failure analysis, caveats
- [`docs/reflection.md`](docs/reflection.md) - trade-offs, what I would improve next
- [`docs/demo_script.md`](docs/demo_script.md) - 7-minute walkthrough for an interview
- [`docs/video_script.md`](docs/video_script.md) - 4-minute recorded demo script (Hot, Warm, Cold, adversarial)
- [`docs/interview_guide.md`](docs/interview_guide.md) - 30 likely interview questions with answers
- [`docs/module_guide.md`](docs/module_guide.md) - file-by-file guide to the codebase
