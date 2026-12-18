# Reflection

## What I built and why

The core design decision was to make the LLM do exactly one job - extract structured facts from one message - and keep every decision that affects a customer (score, category, route, message, suppression) in deterministic Python. That gave me three things an interviewer or a sales manager can check: a score is explainable line by line, the same extracted facts always produce the same decision, and prompt-injection text cannot change the outcome. The LLM's failure modes are contained by schema validation, one repair attempt, and a low-confidence fallback that goes to a human.

The second decision was to make the whole thing runnable with no API key. The default `mock` mode is a deterministic, rule-based stand-in that returns the same JSON schema a live model must return. It made the 357 tests, the CLI demo, the dashboard and the evaluation harness fast and reproducible. The cost is that mock numbers only validate the pipeline and harness, not real model accuracy - so every report says that in bold and the harness accepts `LLM_MODE=live` without code changes.

## Trade-offs I made deliberately

| Decision | Alternative | Why I chose it |
|---|---|---|
| Deterministic scoring rubric | Ask the LLM for a 0-100 score | Consistency, explainability, injection resistance, testability |
| Regex guardrails (opt-out, sensitive, injection) in addition to the prompt | Rely on the LLM to flag unsafe messages | Safety must not depend on model quality; regexes are predictable and unit-testable |
| One repair attempt, then fallback | Retry the same prompt repeatedly | A validation error usually needs the error message fed back; repeated identical calls add latency and cost without fixing schema mistakes |
| Confidence below 0.55 -> human review | Send a message anyway | A wrong automated sales message costs more than a short human review |
| Duplicate rules on email, phone, contact+message, message text | Fuzzy name/company matching | Rules are explainable and have no false-positive surprises; fuzzy matching is a future improvement |
| Simulated delivery with deterministic failure hooks | Stub that always succeeds | Failure paths (failed message, failed event, status unchanged, retry allowed) are exercised by tests and the demo |
| SQLite with portable column types | PostgreSQL + Alembic from day one | Zero setup for a reviewer; switching `DATABASE_URL` is the only change needed for Postgres |
| Pure-Python metrics | scikit-learn | Keeps dependencies small and the metric definitions visible and testable |
| Single synchronous intake | Queue/worker from day one | One lead is one LLM call plus local DB work; the workflow is a function that can move behind a queue later without changing services |
| Versioned prompts in one file | Prompts scattered or stored in a database | Reviewable like code, easy to diff `v1_basic` vs `v2_guarded`, and the harness switches variants per run |

## What went well

- The safety priority order (opt-out > sensitive > injection > low confidence > Hot > Warm > Cold) turned out to be the cleanest way to express the business rules, and every test maps naturally to it.
- Separating "extraction" (LLM) from "judgement" (Python) made the evaluation meaningful: the rubric itself is unit-tested, so the harness only measures extraction quality and routing consequences.
- The failure paths got first-class treatment (retry, repair, fallback, delivery failure, DB error -> 503 + JSONL fallback). Writing tests for them forced the extractor to report accurate attempt counts and made the workflow behave predictably under failure.
- The dataset's seven groups (hot, warm, cold, ambiguous, duplicates, adversarial, noisy) exposed real gaps in the naive baseline: Hinglish timelines, decision-maker phrasing like "CTO", vendor pitches phrased as questions, and confidence calibration on one-word messages.
- The mock being variant-aware made the `v1_basic` vs `v2_guarded` comparison concrete offline: 30/46 vs 46/46 entries passed, 4 vs 0 unsafe automations, 28k vs 59k tokens.

## What I would improve next

1. **Run the harness against a live model** and analyse the real failure list before changing any prompt. The most valuable next experiment is a live baseline, not more mock tuning.
2. **Grow and diversify the dataset**: more Hinglish, mixed-language, typo-heavy messages, real anonymised enquiries, and a few adversarial cases aimed at the scoring rubric. Keep `v1_basic` frozen as the baseline.
3. **Few-shot examples in the prompt** for the specific ambiguities seen in live failures, measured against the same harness to catch regressions.
4. **Provider-native structured outputs** (JSON schema / function calling) where supported, keeping the Pydantic validation and repair path as a safety net.
5. **Follow-up conversation handling**: today an inbound reply creates a new event; recognising replies to an existing thread and updating the same lead is a natural extension.
6. **Real delivery adapters** (email, SMS, WhatsApp, Instagram) behind the existing `simulate_delivery` contract, with retries and dead-letter handling.
7. **Migrations and auth**: Alembic for schema changes and an API-key or OAuth layer before exposing webhooks publicly.
8. **Operations**: expose review tasks as a queue view, add a "resolve review task" endpoint, and add metrics (Hot recall over time, unsafe automation incidents, cost per lead) to the dashboard.

## Honest limitations

- The evaluation numbers in this repository are mock-mode numbers. They validate the harness and the deterministic pipeline; they are not evidence of real LLM accuracy.
- The dataset is small (46 entries, hand-labelled) and reflects my assumptions about Prewise's business.
- The mock is a substantial piece of regex code; it is a test double, not a product feature, and should not be mistaken for the AI.
- Duplicate detection is rule-based and can miss the same person writing from a different email with a different message.
- The live client maps provider errors to transient/permanent classes, but it has not been exercised against a real provider endpoint in this environment (no API key available).
- Delivery is simulated, and the dashboard reads the in-process API rather than a deployed service.

## What I learned

- Writing the evaluation harness before polishing the mock exposed that "the mock passes everything" is not the point - the point is that the harness, metrics, report and failure analysis work end to end and would give honest numbers with a real model.
- Guardrail ordering matters as much as detection: an opt-out message that also sounds like a complaint must not create a support escalation; a prompt-injection message that contains a real requirement must still be capped and reviewed.
- Good failure tests (transient exhaustion, invalid output twice, permanent auth error, dropped database table, missing API key) are cheap to write and catch real bugs - the attempt counter, the fallback review task and the 503 envelope all came from writing them.
- Explicit assumptions in docs ("mock numbers are not real accuracy", "delivery is simulated", "no fuzzy matching") make a take-home much easier to evaluate fairly.
