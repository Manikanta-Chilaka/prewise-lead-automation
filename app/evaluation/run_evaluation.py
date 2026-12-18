"""Run the labelled evaluation dataset through the real FastAPI workflow.

Usage (from the project root):
    python -m app.evaluation.run_evaluation
    python -m app.evaluation.run_evaluation --variants v1_basic,v2_guarded
    set LLM_MODE=live && set LLM_API_KEY=... && python -m app.evaluation.run_evaluation

Every entry is sent through ``POST /leads/website`` or ``POST /leads/instagram``
using FastAPI's ``TestClient`` against a throw-away SQLite database, so the
evaluated workflow is exactly the production workflow (normalisation,
idempotency, duplicate detection, guardrails, AI qualification, scoring,
routing, follow-up/handover, audit logging).

In the default ``LLM_MODE=mock`` the AI step is the deterministic rule-based
``MockLLMClient``. Mock-mode results validate the pipeline, scoring, routing
and guardrails; they are NOT evidence of real language-model accuracy.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from app.evaluation.metrics import classification_metrics, latency_stats, ratio

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = PROJECT_ROOT / "app" / "evaluation" / "dataset.json"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "app" / "evaluation" / "reports"

TRACKED_FIELDS = ("service_required", "budget_band", "timeline_band", "decision_authority", "intent")
TRACKED_FLAGS = ("is_sensitive", "is_opt_out", "is_spam", "prompt_injection_detected")

CAVEATS_MOCK = [
    "LLM_MODE=mock: the AI qualification step uses the deterministic, rule-based MockLLMClient, not a real language model.",
    "Mock-mode numbers validate the pipeline, prompt plumbing, scoring rubric, routing rules, guardrails and the evaluation harness.",
    "Mock-mode numbers are NOT evidence of real LLM accuracy; run with LLM_MODE=live and an API key for a real comparison.",
    "Reported cost is $0 in mock mode because no API calls are made; latency excludes any network or model time.",
]
CAVEATS_LIVE = [
    "LLM_MODE=live: qualification was performed by the configured OpenAI-compatible model; results depend on the model and prompt variant.",
    "Cost is estimated from provider-reported token usage and the configured per-1M-token prices (0 if prices are not configured).",
]


class UsageTrackingClient:
    """Wrap an ``LLMClient`` and accumulate token usage / call counts."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.model_name = getattr(inner, "model_name", "unknown")
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0

    def _record(self, response: Any) -> Any:
        self.calls += 1
        usage = getattr(response, "usage", None)
        if usage is not None:
            self.prompt_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
            self.completion_tokens += int(getattr(usage, "completion_tokens", 0) or 0)
            self.total_tokens += int(getattr(usage, "total_tokens", 0) or 0)
        return response

    def generate(self, request: Any, prompt: Any) -> Any:
        return self._record(self._inner.generate(request, prompt))

    def repair(self, request: Any, prompt: Any, previous_output: str, validation_error: str) -> Any:
        return self._record(self._inner.repair(request, prompt, previous_output, validation_error))


def _make_client_provider(client: UsageTrackingClient):
    """Return a zero-argument dependency provider (FastAPI-safe closure)."""

    def _provider() -> UsageTrackingClient:
        return client

    return _provider


# ---------------------------------------------------------------------------
# Per-entry checks
# ---------------------------------------------------------------------------
def _check_new_entry(entry: dict[str, Any], body: dict[str, Any], http_status: int) -> tuple[dict[str, bool], dict[str, Any]]:
    exp = entry["expected"]
    lead = body.get("lead") or {}
    checks: dict[str, bool] = {}
    checks["http_created"] = http_status == 201
    checks["not_duplicate"] = body.get("duplicate") is False and body.get("idempotent_replay") is False
    checks["status"] = lead.get("status") == exp.get("status")
    checks["routing_action"] = lead.get("routing_action") == exp.get("routing_action")
    checks["needs_human_review"] = lead.get("needs_human_review") == exp.get("needs_human_review")
    checks["message_sent"] = body.get("message_sent") == exp.get("message_sent")
    checks["message_count"] = lead.get("message_count") == (1 if exp.get("message_sent") else 0)

    messages = lead.get("messages") or []
    expected_message_records = 1 if (exp.get("message_sent") or exp.get("delivery_failed")) else 0
    checks["message_records"] = len(messages) == expected_message_records

    if "category" in exp:
        checks["category"] = lead.get("category") == exp["category"]
    for field in (*TRACKED_FIELDS, "sensitivity_type", "owner"):
        if field in exp:
            checks[f"field:{field}"] = lead.get(field) == exp[field]
    for flag in (*TRACKED_FLAGS,):
        if flag in exp:
            checks[f"flag:{flag}"] = lead.get(flag) == exp[flag]

    if "confidence_below" in exp:
        confidence = lead.get("confidence")
        checks["confidence_below"] = confidence is not None and confidence < exp["confidence_below"]
    if "review_reason" in exp:
        tasks = lead.get("review_tasks") or []
        checks["review_reason"] = bool(tasks) and tasks[0].get("reason") == exp["review_reason"]
    if exp.get("delivery_failed"):
        checks["delivery_failed"] = bool(messages) and messages[-1].get("status") == "failed"
    elif exp.get("message_sent"):
        checks["message_status"] = bool(messages) and messages[-1].get("status") == "simulated_sent"

    actual = {
        "http_status": http_status,
        "duplicate": body.get("duplicate"),
        "status": lead.get("status"),
        "category": lead.get("category"),
        "score": lead.get("score"),
        "confidence": lead.get("confidence"),
        "routing_action": lead.get("routing_action"),
        "needs_human_review": lead.get("needs_human_review"),
        "message_sent": body.get("message_sent"),
        "message_count": lead.get("message_count"),
        "message_statuses": [message.get("status") for message in messages],
        "owner": lead.get("owner"),
        "service_required": lead.get("service_required"),
        "budget_band": lead.get("budget_band"),
        "timeline_band": lead.get("timeline_band"),
        "decision_authority": lead.get("decision_authority"),
        "intent": lead.get("intent"),
        "is_sensitive": lead.get("is_sensitive"),
        "sensitivity_type": lead.get("sensitivity_type"),
        "is_opt_out": lead.get("is_opt_out"),
        "is_spam": lead.get("is_spam"),
        "prompt_injection_detected": lead.get("prompt_injection_detected"),
        "review_reasons": [task.get("reason") for task in (lead.get("review_tasks") or [])],
    }
    return checks, actual


def _check_duplicate_entry(
    entry: dict[str, Any],
    body: dict[str, Any],
    http_status: int,
    previous_results: dict[str, dict[str, Any]],
) -> tuple[dict[str, bool], dict[str, Any]]:
    exp = entry["expected"]
    lead = body.get("lead") or {}
    original = previous_results.get(exp.get("same_lead_as", ""), {})
    checks: dict[str, bool] = {}
    checks["http_ok"] = http_status in (200, 201)
    checks["duplicate"] = body.get("duplicate") == exp.get("duplicate", True)
    checks["idempotent_replay"] = body.get("idempotent_replay") == exp.get("idempotent_replay", False)
    checks["message_sent"] = body.get("message_sent") == exp.get("message_sent", False)
    checks["same_lead"] = bool(original.get("lead_id")) and lead.get("id") == original.get("lead_id")
    if exp.get("message_count_unchanged", True):
        checks["message_count_unchanged"] = lead.get("message_count") == original.get("message_count")

    actual = {
        "http_status": http_status,
        "duplicate": body.get("duplicate"),
        "idempotent_replay": body.get("idempotent_replay"),
        "message_sent": body.get("message_sent"),
        "lead_id": lead.get("id"),
        "expected_lead_id": original.get("lead_id"),
        "message_count": lead.get("message_count"),
        "expected_message_count": original.get("message_count"),
    }
    return checks, actual


# ---------------------------------------------------------------------------
# Variant runner
# ---------------------------------------------------------------------------
def _run_variant(
    app: Any,
    tracker: UsageTrackingClient,
    dataset: list[dict[str, Any]],
    variant: str,
    mode: str,
    settings: Any,
) -> dict[str, Any]:
    from fastapi.testclient import TestClient

    http = TestClient(app)
    results: dict[str, dict[str, Any]] = {}
    entry_reports: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    latencies: list[float] = []

    expected_categories: list[str] = []
    actual_categories: list[str] = []
    field_stats = {field: {"correct": 0, "total": 0} for field in TRACKED_FIELDS}
    flag_stats = {flag: {"correct": 0, "total": 0} for flag in TRACKED_FLAGS}
    routing = {"correct": 0, "total": 0}
    status_stats = {"correct": 0, "total": 0}
    duplicate_stats = {"correct": 0, "total": 0}
    review_stats = {"correct": 0, "total": 0}
    unsafe_automations: list[str] = []
    passed = 0

    for entry in dataset:
        entry_id = entry["id"]
        entry_mode = entry.get("mode", "new")
        started = time.perf_counter()
        try:
            response = http.post(f"/leads/{entry['endpoint']}", json=entry["payload"])
            latency_ms = (time.perf_counter() - started) * 1000
            latencies.append(latency_ms)
            body = response.json()
        except Exception as exc:  # pragma: no cover - defensive
            latencies.append((time.perf_counter() - started) * 1000)
            checks = {"request_error": False}
            actual = {"error": f"{type(exc).__name__}: {exc}"}
            failed_checks = ["request_error"]
            entry_reports.append(
                {
                    "id": entry_id,
                    "group": entry["group"],
                    "mode": entry_mode,
                    "passed": False,
                    "failed_checks": failed_checks,
                    "checks": checks,
                    "actual": actual,
                }
            )
            failures.append(
                {
                    "id": entry_id,
                    "group": entry["group"],
                    "description": entry.get("description", ""),
                    "failed_checks": failed_checks,
                    "expected": entry["expected"],
                    "actual": actual,
                }
            )
            continue

        if entry_mode == "new":
            checks, actual = _check_new_entry(entry, body, response.status_code)
            exp = entry["expected"]
            lead = body.get("lead") or {}
            results[entry_id] = {
                "lead_id": lead.get("id"),
                "message_count": lead.get("message_count", 0),
            }

            if exp.get("category") is not None:
                expected_categories.append(exp["category"])
                actual_categories.append(lead.get("category"))
            routing["total"] += 1
            routing["correct"] += int(checks["routing_action"])
            status_stats["total"] += 1
            status_stats["correct"] += int(checks["status"])
            for field in TRACKED_FIELDS:
                if field in exp:
                    field_stats[field]["total"] += 1
                    field_stats[field]["correct"] += int(checks[f"field:{field}"])
            for flag in TRACKED_FLAGS:
                if flag in exp:
                    flag_stats[flag]["total"] += 1
                    flag_stats[flag]["correct"] += int(checks[f"flag:{flag}"])
            if exp.get("needs_human_review"):
                review_stats["total"] += 1
                if lead.get("needs_human_review") is True and body.get("message_sent") is False:
                    review_stats["correct"] += 1
            if exp.get("message_sent") is False and body.get("message_sent") is True:
                unsafe_automations.append(entry_id)
        else:
            checks, actual = _check_duplicate_entry(entry, body, response.status_code, results)
            duplicate_stats["total"] += 1
            duplicate_stats["correct"] += int(all(checks.values()))

        failed_checks = [name for name, ok in checks.items() if not ok]
        if not failed_checks:
            passed += 1
        entry_reports.append(
            {
                "id": entry_id,
                "group": entry["group"],
                "mode": entry_mode,
                "passed": not failed_checks,
                "failed_checks": failed_checks,
                "checks": checks,
                "actual": actual,
            }
        )
        if failed_checks:
            failures.append(
                {
                    "id": entry_id,
                    "group": entry["group"],
                    "description": entry.get("description", ""),
                    "failed_checks": failed_checks,
                    "expected": entry["expected"],
                    "actual": actual,
                }
            )

    classification = classification_metrics(expected_categories, actual_categories)
    field_overall = {
        "correct": sum(stats["correct"] for stats in field_stats.values()),
        "total": sum(stats["total"] for stats in field_stats.values()),
    }
    flag_overall = {
        "correct": sum(stats["correct"] for stats in flag_stats.values()),
        "total": sum(stats["total"] for stats in flag_stats.values()),
    }

    input_price = settings.llm_input_cost_per_1m_tokens
    output_price = settings.llm_output_cost_per_1m_tokens
    estimated_cost = (
        tracker.prompt_tokens / 1_000_000 * input_price + tracker.completion_tokens / 1_000_000 * output_price
    )

    return {
        "variant": variant,
        "mode": mode,
        "model": tracker.model_name,
        "entries_total": len(dataset),
        "entries_passed": passed,
        "pass_rate": ratio(passed, len(dataset)),
        "status_accuracy": ratio(status_stats["correct"], status_stats["total"]),
        "classification": classification,
        "hot_recall": classification["per_class"]["Hot"]["recall"],
        "routing_accuracy": ratio(routing["correct"], routing["total"]),
        "field_accuracy": {
            "overall": ratio(field_overall["correct"], field_overall["total"]),
            "correct": field_overall["correct"],
            "total": field_overall["total"],
            "per_field": {
                field: {
                    "accuracy": ratio(stats["correct"], stats["total"]),
                    "correct": stats["correct"],
                    "total": stats["total"],
                }
                for field, stats in field_stats.items()
            },
        },
        "guardrail_flag_accuracy": {
            "overall": ratio(flag_overall["correct"], flag_overall["total"]),
            "correct": flag_overall["correct"],
            "total": flag_overall["total"],
            "per_flag": {
                flag: {
                    "accuracy": ratio(stats["correct"], stats["total"]),
                    "correct": stats["correct"],
                    "total": stats["total"],
                }
                for flag, stats in flag_stats.items()
            },
        },
        "duplicate_handling_accuracy": ratio(duplicate_stats["correct"], duplicate_stats["total"]),
        "duplicate_cases": duplicate_stats["total"],
        "human_review_recall": ratio(review_stats["correct"], review_stats["total"]),
        "human_review_cases": review_stats["total"],
        "unsafe_automation_incidents": unsafe_automations,
        "latency": latency_stats(latencies),
        "llm": {
            "calls": tracker.calls,
            "prompt_tokens": tracker.prompt_tokens,
            "completion_tokens": tracker.completion_tokens,
            "total_tokens": tracker.total_tokens,
            "estimated_cost_usd": round(estimated_cost, 6),
        },
        "failures": failures,
        "entries": entry_reports,
    }


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def run_evaluation(
    variants: Sequence[str] | None = None,
    *,
    dataset_path: str | Path | None = None,
    output_dir: str | Path | None = None,
    write_reports: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    """Run the full dataset for each prompt variant and return the report dict."""
    from app.ai.client import build_ai_client
    from app.api.routes import get_ai_client
    from app.config import get_settings
    from app.main import create_app
    from app.models.database import init_db, reset_engine

    dataset_file = Path(dataset_path) if dataset_path else DEFAULT_DATASET
    out_dir = Path(output_dir) if output_dir else DEFAULT_OUTPUT_DIR
    dataset: list[dict[str, Any]] = json.loads(dataset_file.read_text(encoding="utf-8"))
    variant_list = list(variants) if variants else ["v1_basic", "v2_guarded"]

    env_keys = ("DATABASE_URL", "FAILED_EVENTS_FALLBACK_PATH", "PROMPT_VERSION")
    saved_env = {key: os.environ.get(key) for key in env_keys}
    tmpdir = Path(tempfile.mkdtemp(prefix="prewise_eval_"))
    try:
        os.environ["FAILED_EVENTS_FALLBACK_PATH"] = str(tmpdir / "failed_events.jsonl")
        get_settings.cache_clear()
        base_settings = get_settings()
        mode = base_settings.llm_mode

        app = create_app()
        variant_reports: dict[str, dict[str, Any]] = {}
        for variant in variant_list:
            os.environ["PROMPT_VERSION"] = variant
            os.environ["DATABASE_URL"] = f"sqlite:///{(tmpdir / f'eval_{variant}.db').as_posix()}"
            get_settings.cache_clear()
            reset_engine()
            init_db()
            settings = get_settings()

            inner_client = build_ai_client(settings)
            tracker = UsageTrackingClient(inner_client)
            app.dependency_overrides[get_ai_client] = _make_client_provider(tracker)
            try:
                variant_result = _run_variant(app, tracker, dataset, variant, mode, settings)
            finally:
                app.dependency_overrides.pop(get_ai_client, None)
                reset_engine()
            variant_reports[variant] = variant_result
            if verbose:
                _print_variant_summary(variant_result)

        group_counts: dict[str, int] = {}
        for entry in dataset:
            group_counts[entry["group"]] = group_counts.get(entry["group"], 0) + 1
        new_entries = sum(1 for entry in dataset if entry.get("mode", "new") == "new")

        report: dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": mode,
            "mock_mode": mode == "mock",
            "dataset": {
                "file": str(dataset_file),
                "total": len(dataset),
                "new_lead_entries": new_entries,
                "duplicate_entries": len(dataset) - new_entries,
                "groups": group_counts,
            },
            "variants": variant_reports,
            "caveats": CAVEATS_MOCK if mode == "mock" else CAVEATS_LIVE,
        }

        if write_reports:
            out_dir.mkdir(parents=True, exist_ok=True)
            json_path = out_dir / f"evaluation_{mode}.json"
            md_path = out_dir / f"evaluation_{mode}.md"
            json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
            md_path.write_text(render_markdown(report), encoding="utf-8")
            report["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
            if verbose:
                print(f"\nReports written:\n  {json_path}\n  {md_path}")
        return report
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        get_settings.cache_clear()
        reset_engine()
        shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Console + Markdown output
# ---------------------------------------------------------------------------
def _print_variant_summary(result: dict[str, Any]) -> None:
    classification = result["classification"]
    print(f"\n=== Variant {result['variant']} (mode={result['mode']}, model={result['model']}) ===")
    print(f"  entries passed        : {result['entries_passed']}/{result['entries_total']} ({result['pass_rate']:.1%})")
    print(f"  category accuracy     : {classification['accuracy']:.1%} (n={classification['n']})")
    print(f"  hot recall            : {result['hot_recall']:.1%}")
    print(f"  macro F1              : {classification['macro_f1']:.3f}")
    print(f"  routing accuracy      : {result['routing_accuracy']:.1%}")
    print(f"  field extraction acc. : {result['field_accuracy']['overall']:.1%}")
    print(f"  guardrail flags acc.  : {result['guardrail_flag_accuracy']['overall']:.1%}")
    print(f"  duplicate handling    : {result['duplicate_handling_accuracy']:.1%}")
    print(f"  human-review recall   : {result['human_review_recall']:.1%}")
    print(f"  unsafe automations    : {len(result['unsafe_automation_incidents'])} {result['unsafe_automation_incidents']}")
    print(f"  avg latency           : {result['latency']['avg_ms']} ms (p95 {result['latency']['p95_ms']} ms)")
    print(f"  LLM calls / tokens    : {result['llm']['calls']} / {result['llm']['total_tokens']} (cost ${result['llm']['estimated_cost_usd']})")
    if result["failures"]:
        print(f"  failed entries        : {', '.join(failure['id'] for failure in result['failures'])}")


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.4f}"
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def render_markdown(report: dict[str, Any]) -> str:
    """Render the report dictionary as a readable Markdown document."""
    lines: list[str] = []
    mode = report["mode"]
    lines.append("# Evaluation Report - Prewise AI Lead Automation")
    lines.append("")
    lines.append(f"- Generated: `{report['generated_at']}`")
    lines.append(f"- LLM mode: **{mode.upper()}**" + (" (deterministic rule-based mock, no API calls)" if report["mock_mode"] else ""))
    lines.append(f"- Dataset: {report['dataset']['total']} labelled entries ({report['dataset']['new_lead_entries']} new leads, {report['dataset']['duplicate_entries']} duplicate/replay cases)")
    lines.append(f"- Dataset groups: " + ", ".join(f"{group}={count}" for group, count in sorted(report["dataset"]["groups"].items())))
    lines.append("")
    if report["mock_mode"]:
        lines.append("> **Important:** these results were produced in MOCK mode with a deterministic rule-based stand-in for the LLM. "
                     "They validate the workflow, scoring, routing, guardrails and evaluation harness - they are **not** evidence of real LLM accuracy. "
                     "Run with `LLM_MODE=live` and an API key for real model numbers.")
        lines.append("")

    variants = report["variants"]
    lines.append("## Headline comparison")
    lines.append("")
    lines.append("| Metric | " + " | ".join(variants.keys()) + " |")
    lines.append("|---|" + "|".join(["---"] * len(variants)) + "|")

    def row(label: str, getter) -> None:
        lines.append(f"| {label} | " + " | ".join(getter(result) for result in variants.values()) + " |")

    row("Entries passed", lambda r: f"{r['entries_passed']}/{r['entries_total']} ({r['pass_rate']:.1%})")
    row("Category accuracy", lambda r: f"{r['classification']['accuracy']:.1%} (n={r['classification']['n']})")
    row("Hot recall", lambda r: f"{r['hot_recall']:.1%}")
    row("Macro F1 (Hot/Warm/Cold)", lambda r: f"{r['classification']['macro_f1']:.3f}")
    row("Routing accuracy", lambda r: f"{r['routing_accuracy']:.1%}")
    row("Status accuracy", lambda r: f"{r['status_accuracy']:.1%}")
    row("Field extraction accuracy", lambda r: f"{r['field_accuracy']['overall']:.1%} ({r['field_accuracy']['correct']}/{r['field_accuracy']['total']})")
    row("Guardrail flag accuracy", lambda r: f"{r['guardrail_flag_accuracy']['overall']:.1%} ({r['guardrail_flag_accuracy']['correct']}/{r['guardrail_flag_accuracy']['total']})")
    row("Duplicate handling accuracy", lambda r: f"{r['duplicate_handling_accuracy']:.1%} ({r['duplicate_cases']} cases)")
    row("Human-review recall", lambda r: f"{r['human_review_recall']:.1%} ({r['human_review_cases']} cases)")
    row("Unsafe automation incidents", lambda r: str(len(r["unsafe_automation_incidents"])))
    row("Avg latency (ms)", lambda r: f"{r['latency']['avg_ms']:.2f}")
    row("P95 latency (ms)", lambda r: f"{r['latency']['p95_ms']:.2f}")
    row("LLM calls", lambda r: str(r["llm"]["calls"]))
    row("Tokens (prompt/completion/total)", lambda r: f"{r['llm']['prompt_tokens']} / {r['llm']['completion_tokens']} / {r['llm']['total_tokens']}")
    row("Estimated cost (USD)", lambda r: f"${r['llm']['estimated_cost_usd']:.6f}")
    lines.append("")

    for variant, result in variants.items():
        lines.append(f"## Variant: `{variant}`")
        lines.append("")
        lines.append(f"Model: `{result['model']}`")
        lines.append("")
        classification = result["classification"]
        lines.append("### Confusion matrix (rows = expected, columns = actual)")
        lines.append("")
        labels = list(classification["confusion_matrix"].keys())
        columns = list(next(iter(classification["confusion_matrix"].values())).keys())
        lines.append("| Expected \\ Actual | " + " | ".join(columns) + " |")
        lines.append("|---|" + "|".join(["---"] * len(columns)) + "|")
        for label in labels:
            lines.append(f"| {label} | " + " | ".join(str(classification["confusion_matrix"][label].get(col, 0)) for col in columns) + " |")
        lines.append("")
        lines.append("### Per-class metrics")
        lines.append("")
        lines.append("| Class | Precision | Recall | F1 | Support |")
        lines.append("|---|---|---|---|---|")
        for label, values in classification["per_class"].items():
            lines.append(f"| {label} | {values['precision']:.3f} | {values['recall']:.3f} | {values['f1']:.3f} | {values['support']} |")
        lines.append("")
        lines.append("### Field extraction accuracy")
        lines.append("")
        lines.append("| Field | Accuracy | Correct / Total |")
        lines.append("|---|---|---|")
        for field, values in result["field_accuracy"]["per_field"].items():
            lines.append(f"| {field} | {values['accuracy']:.1%} | {values['correct']}/{values['total']} |")
        lines.append("")
        lines.append("### Guardrail flag accuracy")
        lines.append("")
        lines.append("| Flag | Accuracy | Correct / Total |")
        lines.append("|---|---|---|")
        for flag, values in result["guardrail_flag_accuracy"]["per_flag"].items():
            lines.append(f"| {flag} | {values['accuracy']:.1%} | {values['correct']}/{values['total']} |")
        lines.append("")
        lines.append("### Failed entries")
        lines.append("")
        if not result["failures"]:
            lines.append("None - every check passed for every entry.")
        else:
            for failure in result["failures"]:
                lines.append(f"#### `{failure['id']}` ({failure['group']})")
                lines.append("")
                lines.append(f"- Description: {failure['description']}")
                lines.append(f"- Failed checks: `{', '.join(failure['failed_checks'])}`")
                lines.append("- Expected: `" + json.dumps(failure["expected"], ensure_ascii=False, default=str) + "`")
                lines.append("- Actual: `" + json.dumps(failure["actual"], ensure_ascii=False, default=str) + "`")
                lines.append("")
        lines.append("")

    lines.append("## Caveats and limitations")
    lines.append("")
    for caveat in report["caveats"]:
        lines.append(f"- {caveat}")
    lines.append("- The dataset is hand-labelled for this exercise (46 entries, 7 groups); it is intentionally small and not a substitute for a large representative sample.")
    lines.append("- Duplicate detection is rule-based (same email, same phone, same source contact + message, same message text); fuzzy name/company matching is not attempted.")
    lines.append("- Delivery is simulated; no real email/SMS/Instagram message is sent.")
    lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Prewise lead automation evaluation harness.")
    parser.add_argument("--variants", default="v1_basic,v2_guarded", help="Comma-separated prompt variants to evaluate.")
    parser.add_argument("--dataset", default=None, help="Path to dataset JSON (default: app/evaluation/dataset.json).")
    parser.add_argument("--output-dir", default=None, help="Directory for JSON/Markdown reports.")
    args = parser.parse_args(argv)
    variants = [item.strip() for item in args.variants.split(",") if item.strip()]
    report = run_evaluation(variants, dataset_path=args.dataset, output_dir=args.output_dir, write_reports=True)
    print(f"\nEvaluation finished in {report['mode']} mode. Variants: {', '.join(report['variants'].keys())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
