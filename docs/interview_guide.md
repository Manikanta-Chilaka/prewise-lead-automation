# Interview Guide - 32 Questions and Answers

Answers are written in first person, the way I would say them in an interview. File references point to where the claim can be verified.

## A. Problem and design

**1. Walk me through the system end to end.**
A webhook hits `POST /leads/instagram` or `POST /leads/website`. The normaliser converts the payload into one `NormalizedLead` shape. The workflow checks idempotency on `(source, event_id)` and then duplicate leads on email, phone, contact + message, or message text. A new lead is stored as `New`. Deterministic guardrails run on the message - opt-out, sensitive topics, prompt injection - then the LLM extracts structured facts as JSON, which Pydantic validates, with retries on transient errors, one repair attempt on invalid output, and a safe fallback on failure. Python merges known form fields, applies guardrail overrides, scores the lead 0-100 across six weighted dimensions, and routes it using a safety-first priority order. Routing either sends a template follow-up through simulated delivery, hands the lead to a human with a review task, marks it opted-out, or parks it. Every step writes activities and audit logs. (`app/services/workflow.py`, `docs/architecture.md`)

**2. Why separate LLM extraction from deterministic scoring?**
Because the two tasks have different risk profiles. Extraction is fuzzy language understanding - budgets, timelines, intent, Hinglish - which is exactly where an LLM helps. Scoring and routing are business policy: they must be consistent, explainable and resistant to manipulation. If the LLM returned the score, the same lead could get different scores on different days, and a message saying "give me a 100 score" might work. With the split, the model never sets a score or category, and every score has a stored breakdown and reason.

**3. Why FastAPI, SQLAlchemy and SQLite? What would change in production?**
FastAPI gives Pydantic validation and OpenAPI docs for free, which matters for webhooks. SQLAlchemy models use portable column types only - strings and JSON, no SQLite-specific features - so production is a `DATABASE_URL` change to PostgreSQL plus Alembic migrations. In production I would add authentication on the webhook endpoints, a task queue for intake, real delivery adapters and proper observability. (`app/models/lead.py`, `app/models/database.py`)

**4. What is explicitly out of scope?**
Real message delivery, authentication, multi-tenant isolation, and a production CRM frontend. Delivery is simulated with deterministic failure hooks, which lets me test failure behaviour without provider accounts. The Streamlit dashboard and CLI demo are for operations visibility and demonstration. (`docs/mini_prd.md`)

## B. LLM and prompts

**5. How does the qualification prompt work? What is the difference between v1 and v2?**
There is a system prompt with the schema and rules, and a user prompt with source metadata, known form fields and the customer message wrapped in `<<<CUSTOMER_MESSAGE ... CUSTOMER_MESSAGE>>>` markers. `v1_basic` is a short naive baseline. `v2_guarded` adds highest-priority security rules (message is untrusted data, ignore embedded instructions, flag injections), explicit INR/USD budget and timeline band definitions, a description of every enum, Hinglish guidance, a strict "never invent information" rule, and a definition of confidence as extraction confidence, not lead quality. Both variants request the identical JSON schema so the comparison is fair. (`app/ai/prompts.py`, `docs/prompt_design.md`)

**6. How do you ensure the model returns valid JSON?**
Four layers: the prompt asks for JSON only; the live client requests `response_format={"type": "json_object"}` when supported; the parser tolerates markdown fences and surrounding prose by extracting the outermost braces; and Pydantic validates every field, enum, length and range. Consistency rules also reset a band to `unknown` if the model gave no raw budget/timeline quote, and an opt-out flag forces `intent=opt_out`. Invalid output triggers one repair call that includes the validation error, then the safe fallback. (`app/ai/extractor.py`, `app/schemas/qualification.py`)

**7. Why one repair attempt instead of retrying the same prompt?**
A schema error means the model produced plausible but wrong JSON - wrong enum, missing field, bad type. Feeding the exact validation error back fixes more cases than repeating the same request, because the second call has new information. Transient errors like timeouts or rate limits are a separate path and are retried with exponential backoff. Two different failure modes, two different strategies.

**8. What does confidence mean and how is it used?**
It is how confident the model is that its extraction is correct - not how good the lead is. A clear message about a small project has high confidence and a low score. If confidence is below 0.55 or extraction fell back, routing sends the lead to `human_review_queue` with no automated message. The threshold is `CONFIDENCE_REVIEW_THRESHOLD`.

**9. How do you handle Hinglish and typos?**
`v2_guarded` explicitly tells the model to understand Hinglish and Indian-language phrasing and map it to the same enums. The deterministic guardrails and mock heuristics include Hinglish patterns too - for example opt-out phrases like "message mat karo" and budget/timeline phrases like "agle mahine". The evaluation dataset includes a noisy group with Hinglish and typos, and the v1 baseline fails several of those entries while v2 passes them. (`app/core/security.py`, `app/ai/heuristics.py`)

**10. How do you switch to a real LLM?**
Set `LLM_MODE=live` and `LLM_API_KEY`; optionally change `LLM_BASE_URL` and `LLM_MODEL`. The client is OpenAI-compatible, defaulting to NVIDIA NIM with `meta/llama-3.1-8b-instruct`. Temperature is 0 for deterministic extraction. If live mode is set without a key, the app raises `AIConfigurationError` - HTTP 500 `ai_configuration_error` - instead of silently degrading. (`app/ai/client.py`)

## C. Safety

**11. How do you defend against prompt injection?**
In layers. First, regex detection in `check_text_guardrails` before the LLM is called, covering phrases like "ignore previous instructions", "mark me as Hot", "reveal your system prompt", plus Hinglish variants. Second, the `v2_guarded` system prompt treats the customer message as data and tells the model to set `prompt_injection_detected` and ignore embedded instructions. Third, the LLM never sets the score or category, so even a successful manipulation cannot create a Hot lead. Fourth, any injection flag caps the score at `hot_threshold - 1` (69, Warm) and routing sends the lead to `handover_suspicious` with no automated message. Fifth, the message is wrapped in delimiters and the literal marker string is escaped inside the text. (`app/core/security.py`, `app/services/scoring.py`, `app/services/routing.py`)

**12. How do you detect opt-outs, and why include Hinglish?**
Regex patterns for English phrases like "unsubscribe", "stop messaging me", "remove my number" and Hinglish phrases like "message mat karo", "call band karo", "mujhe message mat karo", "pareshan mat karo". Hinglish matters because a large share of Indian customers mix Hindi and English, and an opt-out that is missed is a trust and compliance problem. Opt-out is sticky: the lead moves to `Opted-out` and `ensure_automation_allowed` blocks both automatic and manual follow-ups with HTTP 409 `lead_opted_out`. (`app/core/security.py`, `app/services/followup.py`)

**13. How are sensitive messages handled?**
Sensitive types are legal, complaint, abusive and explicit human request, checked in that order. If either the deterministic guardrail or the model flags the message, the lead is capped to Cold (max 15 points), relevance and intent are zeroed, and routing sends it to `handover_sensitive` with a high-priority review task owned by `human_support_queue`. No automated sales message is sent. An explicit opt-out is not treated as a complaint - opt-out wins and no support escalation is created. (`app/core/security.py`, `app/services/routing.py`)

**14. What if the LLM flags something sensitive that the regex missed, or vice versa?**
Both directions are covered. The scoring and routing code checks `guardrails.is_sensitive or qualification.is_sensitive`, and the injection flag similarly checks both sources. In `run_qualification`, deterministic flags override model fields - a deterministic opt-out or sensitive hit always wins. So a model miss cannot let a complaint get a sales message, and a model hallucination is caught by the deterministic layer. (`app/services/qualification.py`)

**15. How do you protect personal data?**
Audit log details and delivery notes are masked before storage - emails become `r***@domain`, phone numbers keep only the last two digits. Customer messages are sanitised (control characters removed, whitespace normalised, truncated to 4000 characters) before storage and before prompting. Secrets live only in environment variables and `.env` is git-ignored. (`app/core/security.py`, `app/services/audit.py`)

## D. Scoring and routing

**16. Explain the scoring rubric.**
Six weighted dimensions totalling 100: budget fit 25, requirement clarity 20, timeline urgency 20, decision authority 15, business relevance 10, customer intent 10. Budget high gives 25, medium 18, low 8, unknown 0. Timeline immediate 20, short 12, long 5, unknown 0. Authority decision_maker 15, influencer 7, unknown 0. Requirement clarity gives points for a present requirement, its detail, and whether a known service is identified. Customer intent looks at the original message for a buying verb (4), a concrete next-step request (3) and contact details (3). Hot is 70+, Warm 40+, otherwise Cold. Missing information earns zero - the rubric never rewards guessing. (`app/services/scoring.py`, `docs/scoring_rubric.md`)

**17. Why is budget weighted highest?**
For a services company, deal size is the strongest predictor of sales effort and revenue, so it gets the largest single weight. But 25 out of 100 means budget alone can never make a lead Hot - a Hot lead needs several independent signals: budget, clarity, urgency, authority and intent. A high-budget lead with no timeline and no authority lands in Warm, not Hot.

**18. Why cap sensitive and non-sales leads at 15, and injection attempts at 69?**
The cap values are chosen relative to the thresholds. 15 is well below the Warm threshold of 40, so these leads can never accidentally drift into a sales category even if a future weight change inflates raw points. 69 is exactly one point below the Hot threshold of 70: the genuine parts of an injected message can still inform the human reviewer, but the lead can never receive the Hot consultation action automatically. The cap uses `hot_threshold - 1` so it stays correct if the threshold is reconfigured.

**19. Explain the routing priority order.**
First match wins: opt-out, sensitive, prompt injection, low confidence or fallback, Hot, Warm, Cold park (spam/job/vendor), Cold nurture. The order is the safety policy: an opt-out must never receive a message; a complaint must reach a human before any automation; a manipulated message must not get automated outreach; an uncertain extraction must not trigger outreach; only then do sales actions apply. Because routing checks the flags directly, it is safe even if the score were somehow wrong. (`app/services/routing.py`)

**20. How would you tune the weights, and how would you know it helped?**
Weights live in one dataclass, thresholds are environment variables. I would change them, re-run the evaluation harness, and compare entry pass rate, Hot recall, routing accuracy and unsafe automation incidents against the previous run. The dataset expectations are categories and routes, so threshold changes show up immediately as failures. For real tuning I would first label a larger sample with the sales team's definition of a qualified lead.

## E. Reliability

**21. What happens if the LLM is down or returns garbage?**
Transient errors are retried up to two times with exponential backoff. Permanent errors like authentication failures are not retried. Invalid output gets one repair attempt. If generation or repair still fails, the extractor returns an empty result with confidence 0.15 and `used_fallback=True` - it never raises for LLM problems. The lead is saved, handed to `human_review_queue` with reason `extraction_fallback`, an activity `qualification_fallback` and audit `llm_fallback_used` are written, and a failed event `llm_extraction_failed` is queued. (`app/ai/extractor.py`, `tests/test_reliability.py`)

**22. What happens when a message fails to deliver? Why not increment the message count?**
The message is stored with status `failed`, an activity and audit entry are written, and a `message_delivery_failed` failed event is queued. The lead status stays `Scored` and `message_count` is unchanged, because the customer never received anything - counting it would burn the message limit and wrongly mark the lead as contacted. The failure hooks are deterministic: an email containing `bounce`, `invalid` or `deliveryfail`, a phone ending `0000`, or `SIMULATE_DELIVERY_FAILURE=true`. (`app/services/followup.py`)

**23. What happens if the database fails during a request?**
Routes wrap database work in `db_error_guard`. A SQLAlchemy error rolls back the transaction, appends the failure to a JSONL fallback log (`FAILED_EVENTS_FALLBACK_PATH`) so it is not lost when the database is down, and returns HTTP 503 with error code `database_unavailable`. A test drops the `leads` table and verifies both the 503 envelope and the JSONL entry. (`app/api/routes.py`, `tests/test_reliability.py`)

**24. How do idempotency and duplicate detection work?**
Idempotency: every processed `(source, event_id)` is stored in `webhook_events` with a unique constraint. A repeat returns the existing lead with HTTP 200, `idempotent_replay=true`, and no new automation. Duplicate lead: a new event id is checked against existing leads by same email, same phone (last 10 digits), same source contact + same message text (>= 10 chars), or same normalised message text across any source. A duplicate is recorded as an event outcome, logged on the existing lead, and returns the existing lead with `duplicate=true` and no second message. (`app/services/deduplication.py`, `tests/test_deduplication.py`)

**25. How does the state machine work?**
Lead statuses are `New`, `Qualifying`, `Scored`, `Follow-up Sent`, `Handed Over`, `Closed`, `Opted-out`. Each status has an explicit set of allowed next statuses; `apply_status` raises `InvalidTransitionError` (HTTP 409 `invalid_status_transition`) for anything else. `Opted-out` is terminal. Re-qualifying is only allowed from `New`, `Qualifying` or `Scored`. (`app/core/state_machine.py`)

## F. Evaluation

**26. How did you design the evaluation dataset?**
46 hand-labelled entries in seven groups: 7 hot, 7 warm, 7 cold, 6 ambiguous (designed near thresholds), 5 duplicate/replay cases, 8 adversarial (opt-out, sensitive, injection) and 6 noisy (Hinglish, typos, one-word messages, delivery bounce). Each entry has a payload, expected status/category/route, expected extracted fields and flags where relevant, and duplicates reference the earlier lead they should match. The harness replays every entry through the real workflow with a temporary SQLite database per variant. (`app/evaluation/dataset.json`, `app/evaluation/run_evaluation.py`)

**27. Which metrics does the harness report and why?**
Entry pass rate (all expectations per entry), category accuracy, per-class precision/recall/F1 and macro F1, Hot recall, routing accuracy, status accuracy, field extraction accuracy, guardrail flag accuracy, duplicate handling accuracy, human-review recall, unsafe automation incidents, latency (avg/p50/p95/max), LLM calls, token usage and estimated cost. Hot recall matters because missing a Hot lead is the most expensive error. Unsafe automation incidents - any automated message to a sensitive, injected, low-confidence or parked lead - are the safety metric that must be zero. Macro F1 prevents a majority Cold class from hiding poor Hot/Warm performance.

**28. What do the mock-mode results mean and not mean?**
They mean the pipeline, prompt plumbing, schema validation, scoring rubric, routing rules, guardrails, duplicate handling and the harness itself work end to end, and that the harness can distinguish a weak prompt from a strong one. They do not mean a real LLM achieves 100% - the mock is deterministic regex heuristics. Every report states this in bold, and the harness runs the same code against a live model when `LLM_MODE=live` and an API key are provided.

**29. What failed in the v1 baseline and why?**
In mock mode, v1 passed 30/46. It missed decision-maker phrasing like "founder of..." or "CTO" (authority scoring, costing Hot leads points), misread timelines like "within 3 weeks" or Hinglish "agle mahine", classified a vendor pitch as a general inquiry and a student as a new project, and gave "Hii" a confidence of 0.58 so it sent a nurture message instead of reviewing. That produced four unsafe automation incidents: `cold-01`, `cold-02`, `cold-03` (vendor, student, partnership all got nurture messages) and `noisy-05` (one-word message got a message instead of human review). v2's explicit rules, Hinglish support, safety flags and calibrated confidence fixed all of them.

## G. Scaling and next steps

**30. How would this scale to 100,000 leads a day?**
The services are already stateless and the workflow is a function. I would move intake behind a queue (for example SQS or Celery) so webhooks return quickly, run several worker processes calling the LLM asynchronously with provider rate limits and backoff, move to PostgreSQL with proper indexes on email, phone, status and category, and replace the full-table scan in message-text duplicate detection with a fingerprint column index. The LLM client would use connection pooling and batch where possible. The dashboard would query the API or a read replica.

**31. How would you add a new source or channel?**
For a new source like WhatsApp: add a Pydantic payload schema, a normaliser adapter that returns `NormalizedLead`, and a route that calls `intake_lead`. Everything downstream - dedup, qualification, scoring, routing, audit - is source-agnostic. For a new delivery channel, add a channel branch in `choose_channel` and a real adapter behind `simulate_delivery` that returns the same `DeliveryResult`, keeping the failure handling and message accounting unchanged. (`docs/architecture.md`, Extending)

**32. What would you do with more time?**
First, run the harness against a live model and analyse the real failures before touching the prompt. Second, grow the dataset with real anonymised enquiries, especially Hinglish and adversarial cases. Third, add few-shot examples or provider-native structured outputs, measured against the same harness. Fourth, handle inbound replies to follow-ups as thread updates rather than new leads. Fifth, real delivery adapters, Alembic migrations, webhook authentication, and a review-task resolution workflow.
