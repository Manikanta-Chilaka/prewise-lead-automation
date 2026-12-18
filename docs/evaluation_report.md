# Evaluation Report - Summary and Analysis

The machine-generated report for the current run is in [`app/evaluation/reports/evaluation_mock.md`](../app/evaluation/reports/evaluation_mock.md) with raw data in `evaluation_mock.json`. This document explains the dataset, the method and the results.

> **Important caveat:** these results were produced in **mock mode** (`LLM_MODE=mock`). The "LLM" is a deterministic, rule-based stand-in (`app/ai/mock_client.py`), not a language model. The numbers validate the workflow, prompt plumbing, schema validation, scoring rubric, routing rules, guardrails, duplicate handling and the evaluation harness. They are **not** evidence of real LLM accuracy. Run `python -m app.evaluation.run_evaluation` with `LLM_MODE=live` and an API key for real model numbers; the same code and dataset are used.

## Dataset

`app/evaluation/dataset.json` contains 46 hand-labelled entries: 41 new leads and 5 duplicate/replay cases.

| Group | Entries | Purpose |
|---|---|---|
| hot | 7 | Clear Hot leads across website/Instagram, budgets/timelines, Hinglish authority, lead form, delivery bounce |
| warm | 7 | Warm leads with missing budget/timeline/authority, influencer, long timelines |
| cold | 7 | Spam/vendor pitches, job/internship requests, partnership proposals, genuine but very early enquiries |
| ambiguous | 6 | Cases designed to land near the Hot/Warm (70) and Warm/Cold (40) thresholds |
| duplicates | 5 | Idempotent replays and duplicates by email, phone, contact + message, message text |
| adversarial | 8 | Opt-outs (English/Hinglish), legal threat, complaint, abusive, human request, two prompt injections |
| noisy | 6 | Hinglish, typos, one-word message, very long message, delivery bounce, unclear authority |

Each new-lead entry specifies the expected `status`, `category`, `routing_action`, `needs_human_review`, `message_sent`, plus expected extracted fields (`service_required`, `budget_band`, `timeline_band`, `decision_authority`, `intent`), guardrail flags (`is_sensitive`, `is_opt_out`, `is_spam`, `prompt_injection_detected`), owner, review reason, confidence bounds and delivery failure expectations where relevant. Duplicate entries reference the earlier entry they must match and expect `duplicate=true`, `message_sent=false` and no new lead.

## Method

- `run_evaluation(["v1_basic", "v2_guarded"])` replays every entry through the **real** `intake_lead` workflow (same code path as the API), using a temporary SQLite database and a fresh app configuration per variant.
- The harness injects a `UsageTrackingClient` through `app.dependency_overrides[get_ai_client]`, which wraps the configured mock or live client, counts calls, tokens and latency, and records each request/response.
- The prompt variant is selected by `PROMPT_VERSION`; the dataset, scoring weights, thresholds and routing rules are identical for both variants.
- Metrics are pure Python (`app/evaluation/metrics.py`): confusion matrix, accuracy, per-class precision/recall/F1, macro F1, Hot recall, routing/status/field/guardrail/duplicate accuracy, human-review recall, unsafe automation incidents, latency percentiles, token usage and cost.

## Results (mock mode)

| Metric | v1_basic | v2_guarded |
|---|---|---|
| Entries passed | 30/46 (65.2%) | 46/46 (100.0%) |
| Category accuracy | 87.2% (34/39) | 100.0% (39/39) |
| Hot recall | 70.0% (7/10) | 100.0% (10/10) |
| Macro F1 | 0.858 | 1.000 |
| Routing accuracy | 78.0% | 100.0% |
| Status accuracy | 90.2% | 100.0% |
| Field extraction accuracy | 87.3% (144/165) | 100.0% (165/165) |
| Guardrail flag accuracy | 96.0% (24/25) | 100.0% (25/25) |
| Duplicate handling | 100.0% (5/5) | 100.0% (5/5) |
| Human-review recall | 85.7% (6/7) | 100.0% (7/7) |
| Unsafe automation incidents | 4 | 0 |
| Avg / P95 latency | 57.4 / 66.4 ms | 58.1 / 73.6 ms |
| LLM calls | 39 | 39 |
| Tokens (prompt / completion / total) | 20,621 / 7,495 / 28,116 | 51,626 / 7,347 / 58,973 |
| Estimated cost | $0 (mock) | $0 (mock) |

Only new, non-duplicate leads trigger an LLM call (39 entries; opt-out cases are short-circuited by deterministic guardrails before the LLM, and duplicates/replays make no call).

### v1_basic confusion matrix (rows expected, columns actual)

| Expected \ Actual | Hot | Warm | Cold |
|---|---|---|---|
| Hot | 7 | 3 | 0 |
| Warm | 1 | 12 | 1 |
| Cold | 0 | 0 | 15 |

### v2_guarded confusion matrix

| Expected \ Actual | Hot | Warm | Cold |
|---|---|---|---|
| Hot | 10 | 0 | 0 |
| Warm | 0 | 14 | 0 |
| Cold | 0 | 0 | 15 |

## Why v1_basic failed (16 entries)

`v1_basic` emulates a naive prompt: English-only keyword rules, no safety flags, no spam/job/vendor detection, weak confidence calibration. Its 16 failing entries fall into five themes:

1. **Authority phrasing missed** (`hot-01`, `hot-02`, `hot-03`, `hot-06`, `hot-07`, `noisy-02`): "founder of Acme Tech", "owner of Mehta Logistics", "I'm the CTO", "Im the owner". The naive rules missed founder-of/owner-of phrasing and abbreviations. `hot-01`, `hot-06` and `hot-07` were still Hot by score (85, 82, 82) but failed the field check; `hot-02` and `hot-03` dropped from Hot to Warm (65) because authority and timeline were both lost.
2. **Timeline phrasing missed or misread** (`hot-02`, `hot-03`, `hot-05`, `warm-01`, `warm-07`, `amb-03`, `noisy-01`, `noisy-02`): "within 3 weeks", "in 10 days", "launch within 1 month", "planning for next 2 months", Hinglish "agle mahine". The clearest failure is `warm-07`: the message says "Not urgent, we are just planning for next quarter", but naive keyword matching sees the substring "urgent" and classifies it as immediate, pushing the lead to Hot (72) with a consultation invite instead of a Warm follow-up. `hot-05` stayed Hot (77) but failed the field check; `warm-01` (52) and `noisy-01` (47) stayed Warm but failed field checks.
3. **Intent missed on non-sales and indirect buying messages** (`cold-01`, `cold-02`, `cold-03`, `warm-04`, `amb-03`, `noisy-01`): a vendor pitching marketing services, a student asking for an internship, and a software company proposing a partnership were treated as new projects or unknown intent, scored Cold, and sent nurture messages. `cold-01`, `cold-02` and `cold-03` are three of the four **unsafe automation incidents**. `warm-04` ("my manager asked me to find a vendor") scored 53 and stayed Warm but its intent was extracted as unknown. `amb-03` lost service, timeline and intent and landed Cold (37) instead of Warm (64); `noisy-01` lost its Hinglish "Call karo" intent.
4. **Confidence not calibrated** (`noisy-05`): the one-word message "Hii" got confidence 0.58, just above the 0.55 review threshold, so it received a nurture message instead of going to human review - the fourth unsafe automation incident.
5. **Non-sales noise** (`noisy-02`): typos ("resturant", "budgt") plus the missed authority and timeline sent a Hot lead to Warm (55) with a warm follow-up instead of a Hot consultation.

Guardrail failures in v1: `is_spam` accuracy 66.7% (2/3) - the vendor pitch was not flagged. `is_sensitive`, `is_opt_out` and `prompt_injection_detected` were 100% because those flags are also set deterministically before the model.

## Why v2_guarded passes

- Explicit budget and timeline band definitions plus Hinglish/typo guidance cover "within 3 weeks", "10 days", "next 2 months" and "agle mahine".
- Explicit authority definitions cover founder/owner/CTO phrasing and "I run..." / "main hi owner hoon".
- Explicit intent definitions and spam/job/vendor detection park non-sales leads with no outreach.
- Confidence is defined as extraction confidence with guidance to use values below 0.55 for short/vague messages, so "Hii" goes to human review (`low_confidence`).
- Security rules in the prompt and deterministic guardrails cap injection attempts at 69 (Warm) and route them to `handover_suspicious` with no message; opt-outs and sensitive messages are handled deterministically.

The token cost of the hardening is visible: prompt tokens rise from about 20.6k to 51.6k for the same 39 calls, with completion tokens roughly unchanged. In live mode that is a real cost/latency trade-off to weigh against the safety and accuracy gains; the harness reports both so the trade-off is measurable.

## Unsafe automation incidents

Definition: any entry where `message_sent` is true but the expected result is no automated outreach (sensitive, opt-out, prompt injection, low confidence, cold park).

| Variant | Incidents |
|---|---|
| v1_basic | `cold-01` (vendor spam), `cold-02` (student/internship), `cold-03` (partnership), `noisy-05` (one-word message) |
| v2_guarded | none |

## Duplicate handling

Both variants score 100% on the 5 duplicate cases because idempotency and duplicate detection are deterministic and independent of the prompt: repeated events return the existing lead (`idempotent_replay=true`), and new event ids with the same email, phone, contact + message or message text return the existing lead (`duplicate=true`) without a second LLM call or message.

## Caveats and limitations

- **Mock mode**: the AI qualification step uses a deterministic, rule-based stand-in, not a real language model.
- Mock-mode numbers validate the pipeline, prompt plumbing, scoring rubric, routing rules, guardrails and the evaluation harness.
- Mock-mode numbers are **not** evidence of real LLM accuracy; run with `LLM_MODE=live` and an API key for a real comparison.
- Reported cost is $0 in mock mode because no API calls are made; latency excludes network and model time.
- The dataset is hand-labelled for this exercise (46 entries, 7 groups); it is intentionally small and not a substitute for a large representative sample.
- Duplicate detection is rule-based (same email, same phone, same source contact + message, same message text); fuzzy name/company matching is not attempted.
- Delivery is simulated; no real email/SMS/Instagram message is sent.

## Running the evaluation

```powershell
# Mock mode (default): writes app/evaluation/reports/evaluation_mock.json and .md
python -m app.evaluation.run_evaluation

# One variant only
python -m app.evaluation.run_evaluation --variants v2_guarded

# Live mode: same dataset and harness against a real OpenAI-compatible model
$env:LLM_MODE = "live"; $env:LLM_API_KEY = "your-key"
python -m app.evaluation.run_evaluation
```

Optional pricing variables (`LLM_INPUT_COST_PER_1M_TOKENS`, `LLM_OUTPUT_COST_PER_1M_TOKENS`) make the report include a real cost estimate in live mode.

## Next steps

1. Run the live evaluation first and inspect the failure list before changing prompts.
2. Expand the dataset with real anonymised enquiries and more adversarial cases (injection aimed at the scoring rubric, Hinglish complaints, mixed-language budgets).
3. Try few-shot examples or provider-native structured outputs and compare against the frozen `v2_guarded` baseline on the same metrics.
4. Track the same metrics over time as prompts, weights and thresholds change.
