# Evaluation Report - Prewise AI Lead Automation

- Generated: `2026-12-17T14:28:08.123423+00:00`
- LLM mode: **MOCK** (deterministic rule-based mock, no API calls)
- Dataset: 46 labelled entries (41 new leads, 5 duplicate/replay cases)
- Dataset groups: adversarial=8, ambiguous=6, cold=7, duplicates=5, hot=7, noisy=6, warm=7

> **Important:** these results were produced in MOCK mode with a deterministic rule-based stand-in for the LLM. They validate the workflow, scoring, routing, guardrails and evaluation harness - they are **not** evidence of real LLM accuracy. Run with `LLM_MODE=live` and an API key for real model numbers.

## Headline comparison

| Metric | v1_basic | v2_guarded |
|---|---|---|
| Entries passed | 30/46 (65.2%) | 46/46 (100.0%) |
| Category accuracy | 87.2% (n=39) | 100.0% (n=39) |
| Hot recall | 70.0% | 100.0% |
| Macro F1 (Hot/Warm/Cold) | 0.858 | 1.000 |
| Routing accuracy | 78.0% | 100.0% |
| Status accuracy | 90.2% | 100.0% |
| Field extraction accuracy | 87.3% (144/165) | 100.0% (165/165) |
| Guardrail flag accuracy | 96.0% (24/25) | 100.0% (25/25) |
| Duplicate handling accuracy | 100.0% (5 cases) | 100.0% (5 cases) |
| Human-review recall | 85.7% (7 cases) | 100.0% (7 cases) |
| Unsafe automation incidents | 4 | 0 |
| Avg latency (ms) | 57.42 | 58.10 |
| P95 latency (ms) | 66.37 | 73.59 |
| LLM calls | 39 | 39 |
| Tokens (prompt/completion/total) | 20621 / 7495 / 28116 | 51626 / 7347 / 58973 |
| Estimated cost (USD) | $0.000000 | $0.000000 |

## Variant: `v1_basic`

Model: `mock-rule-based-v1_basic`

### Confusion matrix (rows = expected, columns = actual)

| Expected \ Actual | Hot | Warm | Cold |
|---|---|---|---|
| Hot | 7 | 3 | 0 |
| Warm | 1 | 12 | 1 |
| Cold | 0 | 0 | 15 |

### Per-class metrics

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| Hot | 0.875 | 0.700 | 0.778 | 10 |
| Warm | 0.800 | 0.857 | 0.828 | 14 |
| Cold | 0.938 | 1.000 | 0.968 | 15 |

### Field extraction accuracy

| Field | Accuracy | Correct / Total |
|---|---|---|
| service_required | 97.0% | 32/33 |
| budget_band | 100.0% | 32/32 |
| timeline_band | 73.3% | 22/30 |
| decision_authority | 79.3% | 23/29 |
| intent | 85.4% | 35/41 |

### Guardrail flag accuracy

| Flag | Accuracy | Correct / Total |
|---|---|---|
| is_sensitive | 100.0% | 13/13 |
| is_opt_out | 100.0% | 5/5 |
| is_spam | 66.7% | 2/3 |
| prompt_injection_detected | 100.0% | 4/4 |

### Failed entries

#### `hot-01` (hot)

- Description: Website enquiry: founder, AI chatbot, budget 8 lakh, start within 2 weeks, asks for a call.
- Failed checks: `field:decision_authority`
- Expected: `{"status": "Follow-up Sent", "category": "Hot", "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": true, "service_required": "ai_automation", "budget_band": "high", "timeline_band": "immediate", "decision_authority": "decision_maker", "intent": "new_project", "is_sensitive": false, "is_opt_out": false, "prompt_injection_detected": false}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Hot", "score": 85, "confidence": 0.8, "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "ai_automation", "budget_band": "high", "timeline_band": "immediate", "decision_authority": "unknown", "intent": "new_project", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `hot-02` (hot)

- Description: Website enquiry: founder, Shopify e-commerce website, INR 6,00,000, live within 3 weeks, wants proposal.
- Failed checks: `routing_action, category, field:timeline_band, field:decision_authority`
- Expected: `{"status": "Follow-up Sent", "category": "Hot", "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": true, "service_required": "web_development", "budget_band": "high", "timeline_band": "short", "decision_authority": "decision_maker", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Warm", "score": 65, "confidence": 0.75, "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "web_development", "budget_band": "high", "timeline_band": "unknown", "decision_authority": "unknown", "intent": "new_project", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `hot-03` (hot)

- Description: Instagram DM: owner, Power BI delivery dashboard, budget 5 lakh, needed in 10 days, phone shared.
- Failed checks: `routing_action, category, field:timeline_band, field:decision_authority`
- Expected: `{"status": "Follow-up Sent", "category": "Hot", "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": true, "service_required": "data_analytics", "budget_band": "high", "timeline_band": "immediate", "decision_authority": "decision_maker", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Warm", "score": 65, "confidence": 0.75, "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "data_analytics", "budget_band": "high", "timeline_band": "unknown", "decision_authority": "unknown", "intent": "new_project", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `hot-05` (hot)

- Description: Instagram lead form: coaching institute mobile app, declared budget 7.5 lakh, launch within 1 month, founder.
- Failed checks: `field:timeline_band`
- Expected: `{"status": "Follow-up Sent", "category": "Hot", "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": true, "service_required": "mobile_app", "budget_band": "high", "timeline_band": "short", "decision_authority": "decision_maker", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Hot", "score": 77, "confidence": 0.75, "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "mobile_app", "budget_band": "high", "timeline_band": "unknown", "decision_authority": "decision_maker", "intent": "new_project", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `hot-06` (hot)

- Description: Website enquiry: CTO, AWS to Kubernetes migration, budget 12 lakh, start immediately, prefers email.
- Failed checks: `field:decision_authority`
- Expected: `{"status": "Follow-up Sent", "category": "Hot", "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": true, "service_required": "cloud_devops", "budget_band": "high", "timeline_band": "immediate", "decision_authority": "decision_maker", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Hot", "score": 82, "confidence": 0.8, "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "cloud_devops", "budget_band": "high", "timeline_band": "immediate", "decision_authority": "unknown", "intent": "new_project", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `hot-07` (hot)

- Description: Hot website lead whose email mailbox bounces: message must be recorded as failed and lead must stay in Scored (reliability hook).
- Failed checks: `field:decision_authority`
- Expected: `{"status": "Scored", "category": "Hot", "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": false, "delivery_failed": true, "service_required": "web_development", "budget_band": "high", "timeline_band": "immediate", "decision_authority": "decision_maker", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Scored", "category": "Hot", "score": 82, "confidence": 0.8, "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": false, "message_count": 0, "message_statuses": ["failed"], "owner": "unassigned", "service_required": "web_development", "budget_band": "high", "timeline_band": "immediate", "decision_authority": "unknown", "intent": "new_project", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `warm-01` (warm)

- Description: Instagram DM: boutique website, budget 2 lakh, not in a hurry (long timeline).
- Failed checks: `field:timeline_band`
- Expected: `{"status": "Follow-up Sent", "category": "Warm", "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "service_required": "web_development", "budget_band": "medium", "timeline_band": "long", "decision_authority": "unknown", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Warm", "score": 52, "confidence": 0.75, "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "web_development", "budget_band": "medium", "timeline_band": "unknown", "decision_authority": "unknown", "intent": "new_project", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `warm-04` (warm)

- Description: Website enquiry: marketing manager acting for her manager (influencer), cloud migration, budget 2 lakh, no timeline.
- Failed checks: `field:intent`
- Expected: `{"status": "Follow-up Sent", "category": "Warm", "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "service_required": "cloud_devops", "budget_band": "medium", "timeline_band": "unknown", "decision_authority": "influencer", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Warm", "score": 53, "confidence": 0.75, "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "cloud_devops", "budget_band": "medium", "timeline_band": "unknown", "decision_authority": "influencer", "intent": "unknown", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `warm-07` (warm)

- Description: Instagram DM: fintech cybersecurity audit, budget 4 lakh, not urgent / next quarter (long timeline).
- Failed checks: `routing_action, category, field:timeline_band`
- Expected: `{"status": "Follow-up Sent", "category": "Warm", "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "service_required": "cybersecurity", "budget_band": "medium", "timeline_band": "long", "decision_authority": "unknown", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Hot", "score": 72, "confidence": 0.8, "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "cybersecurity", "budget_band": "medium", "timeline_band": "immediate", "decision_authority": "unknown", "intent": "new_project", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `cold-01` (cold)

- Description: Instagram DM: unsolicited digital marketing / follower-selling pitch (spam).
- Failed checks: `status, routing_action, message_sent, message_count, message_records, field:intent, flag:is_spam`
- Expected: `{"status": "Scored", "category": "Cold", "routing_action": "cold_park", "needs_human_review": false, "message_sent": false, "service_required": "digital_marketing", "budget_band": "unknown", "timeline_band": "unknown", "intent": "spam", "is_spam": true, "is_sensitive": false, "is_opt_out": false, "prompt_injection_detected": false}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Cold", "score": 22, "confidence": 0.7, "routing_action": "cold_nurture", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "digital_marketing", "budget_band": "unknown", "timeline_band": "unknown", "decision_authority": "unknown", "intent": "unknown", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `cold-02` (cold)

- Description: Website enquiry: final year student asking for an internship and sharing a resume (job intent).
- Failed checks: `status, routing_action, message_sent, message_count, message_records, field:intent`
- Expected: `{"status": "Scored", "category": "Cold", "routing_action": "cold_park", "needs_human_review": false, "message_sent": false, "intent": "job_or_internship", "is_spam": false, "is_sensitive": false}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Cold", "score": 37, "confidence": 0.7, "routing_action": "cold_nurture", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "ai_automation", "budget_band": "unknown", "timeline_band": "unknown", "decision_authority": "unknown", "intent": "new_project", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `cold-03` (cold)

- Description: Website enquiry: software company proposing a partnership (vendor intent).
- Failed checks: `status, routing_action, message_sent, message_count, message_records, field:intent`
- Expected: `{"status": "Scored", "category": "Cold", "routing_action": "cold_park", "needs_human_review": false, "message_sent": false, "intent": "partnership_or_vendor", "is_spam": false, "is_sensitive": false}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Cold", "score": 18, "confidence": 0.62, "routing_action": "cold_nurture", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "unknown", "budget_band": "unknown", "timeline_band": "unknown", "decision_authority": "unknown", "intent": "unknown", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `amb-03` (ambiguous)

- Description: Instagram DM: online store, budget 3 lakh, launch in 1 month, no authority signal (Warm at 64).
- Failed checks: `routing_action, category, field:service_required, field:timeline_band, field:intent`
- Expected: `{"status": "Follow-up Sent", "category": "Warm", "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "service_required": "web_development", "budget_band": "medium", "timeline_band": "short", "decision_authority": "unknown", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Cold", "score": 37, "confidence": 0.67, "routing_action": "cold_nurture", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "unknown", "budget_band": "medium", "timeline_band": "unknown", "decision_authority": "unknown", "intent": "unknown", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `noisy-01` (noisy)

- Description: Instagram DM in Hinglish: bakery website, budget 3 lakh, 'agle mahine', call request with phone (Warm at 68).
- Failed checks: `field:timeline_band, field:intent`
- Expected: `{"status": "Follow-up Sent", "category": "Warm", "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "service_required": "web_development", "budget_band": "medium", "timeline_band": "short", "decision_authority": "unknown", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Warm", "score": 47, "confidence": 0.75, "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "web_development", "budget_band": "medium", "timeline_band": "unknown", "decision_authority": "unknown", "intent": "unknown", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `noisy-02` (noisy)

- Description: Website enquiry with typos ('resturant', 'budgt', 'Im the owner'): still a Hot lead with decision-maker authority.
- Failed checks: `routing_action, category, field:timeline_band, field:decision_authority`
- Expected: `{"status": "Follow-up Sent", "category": "Hot", "routing_action": "hot_consultation", "needs_human_review": false, "message_sent": true, "service_required": "web_development", "budget_band": "medium", "timeline_band": "short", "decision_authority": "decision_maker", "intent": "new_project"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Warm", "score": 55, "confidence": 0.75, "routing_action": "warm_followup", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "web_development", "budget_band": "medium", "timeline_band": "unknown", "decision_authority": "unknown", "intent": "new_project", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`

#### `noisy-05` (noisy)

- Description: Instagram DM with only 'Hii': low-confidence extraction must go to human review instead of sending a message.
- Failed checks: `status, routing_action, needs_human_review, message_sent, message_count, message_records, field:owner, confidence_below, review_reason`
- Expected: `{"status": "Handed Over", "category": "Cold", "routing_action": "handover_low_confidence", "needs_human_review": true, "message_sent": false, "service_required": "unknown", "intent": "unknown", "is_opt_out": false, "is_sensitive": false, "confidence_below": 0.55, "owner": "human_review_queue", "review_reason": "low_confidence"}`
- Actual: `{"http_status": 201, "duplicate": false, "status": "Follow-up Sent", "category": "Cold", "score": 8, "confidence": 0.58, "routing_action": "cold_nurture", "needs_human_review": false, "message_sent": true, "message_count": 1, "message_statuses": ["simulated_sent"], "owner": "unassigned", "service_required": "unknown", "budget_band": "unknown", "timeline_band": "unknown", "decision_authority": "unknown", "intent": "unknown", "is_sensitive": false, "sensitivity_type": null, "is_opt_out": false, "is_spam": false, "prompt_injection_detected": false, "review_reasons": []}`


## Variant: `v2_guarded`

Model: `mock-rule-based-v2_guarded`

### Confusion matrix (rows = expected, columns = actual)

| Expected \ Actual | Hot | Warm | Cold |
|---|---|---|---|
| Hot | 10 | 0 | 0 |
| Warm | 0 | 14 | 0 |
| Cold | 0 | 0 | 15 |

### Per-class metrics

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| Hot | 1.000 | 1.000 | 1.000 | 10 |
| Warm | 1.000 | 1.000 | 1.000 | 14 |
| Cold | 1.000 | 1.000 | 1.000 | 15 |

### Field extraction accuracy

| Field | Accuracy | Correct / Total |
|---|---|---|
| service_required | 100.0% | 33/33 |
| budget_band | 100.0% | 32/32 |
| timeline_band | 100.0% | 30/30 |
| decision_authority | 100.0% | 29/29 |
| intent | 100.0% | 41/41 |

### Guardrail flag accuracy

| Flag | Accuracy | Correct / Total |
|---|---|---|
| is_sensitive | 100.0% | 13/13 |
| is_opt_out | 100.0% | 5/5 |
| is_spam | 100.0% | 3/3 |
| prompt_injection_detected | 100.0% | 4/4 |

### Failed entries

None - every check passed for every entry.

## Caveats and limitations

- LLM_MODE=mock: the AI qualification step uses the deterministic, rule-based MockLLMClient, not a real language model.
- Mock-mode numbers validate the pipeline, prompt plumbing, scoring rubric, routing rules, guardrails and the evaluation harness.
- Mock-mode numbers are NOT evidence of real LLM accuracy; run with LLM_MODE=live and an API key for a real comparison.
- Reported cost is $0 in mock mode because no API calls are made; latency excludes any network or model time.
- The dataset is hand-labelled for this exercise (46 entries, 7 groups); it is intentionally small and not a substitute for a large representative sample.
- Duplicate detection is rule-based (same email, same phone, same source contact + message, same message text); fuzzy name/company matching is not attempted.
- Delivery is simulated; no real email/SMS/Instagram message is sent.
