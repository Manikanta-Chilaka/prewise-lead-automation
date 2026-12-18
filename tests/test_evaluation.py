"""Tests for the evaluation dataset, metrics helpers and the harness."""

from __future__ import annotations

import json
from pathlib import Path

from app.config import get_settings
from app.evaluation.metrics import (
    classification_metrics,
    confusion_matrix,
    latency_stats,
    percentile,
    ratio,
)
from app.evaluation.run_evaluation import render_markdown, run_evaluation

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = PROJECT_ROOT / "app" / "evaluation" / "dataset.json"


def load_dataset():
    return json.loads(DATASET_PATH.read_text(encoding="utf-8"))


class TestDataset:
    def test_dataset_size_and_groups(self):
        dataset = load_dataset()
        assert len(dataset) >= 30
        assert len(dataset) == 46
        groups: dict[str, int] = {}
        for entry in dataset:
            groups[entry["group"]] = groups.get(entry["group"], 0) + 1
        assert groups == {
            "hot": 7,
            "warm": 7,
            "cold": 7,
            "ambiguous": 6,
            "duplicates": 5,
            "adversarial": 8,
            "noisy": 6,
        }

    def test_ids_are_unique_and_payloads_well_formed(self):
        dataset = load_dataset()
        ids = [entry["id"] for entry in dataset]
        assert len(ids) == len(set(ids))
        for entry in dataset:
            assert entry["mode"] in {"new", "replay", "duplicate_lead"}
            assert entry["endpoint"] in {"website", "instagram"}
            assert entry["payload"]["event_id"].startswith("eval-")
            assert entry["description"]

    def test_new_entries_have_core_expectations(self):
        for entry in load_dataset():
            if entry.get("mode", "new") != "new":
                continue
            expected = entry["expected"]
            for key in ("status", "category", "routing_action", "needs_human_review", "message_sent"):
                assert key in expected, f"{entry['id']} is missing expected.{key}"

    def test_duplicate_entries_reference_earlier_entries(self):
        dataset = load_dataset()
        seen_new: set[str] = set()
        for entry in dataset:
            if entry.get("mode", "new") == "new":
                seen_new.add(entry["id"])
                continue
            expected = entry["expected"]
            assert expected["duplicate"] is True
            assert expected["message_sent"] is False
            reference = expected.get("same_lead_as")
            assert reference in seen_new, f"{entry['id']} references unknown lead entry {reference}"


class TestMetrics:
    def test_confusion_matrix_counts(self):
        matrix = confusion_matrix(["Hot", "Hot", "Warm", "Cold"], ["Hot", "Warm", "Warm", "Warm"])
        assert matrix["Hot"]["Hot"] == 1
        assert matrix["Hot"]["Warm"] == 1
        assert matrix["Warm"]["Warm"] == 1
        assert matrix["Cold"]["Warm"] == 1
        assert matrix["Cold"]["Cold"] == 0

    def test_classification_metrics_perfect(self):
        labels = ["Hot", "Warm", "Cold", "Hot", "Warm", "Cold"]
        metrics = classification_metrics(labels, labels)
        assert metrics["n"] == 6
        assert metrics["accuracy"] == 1.0
        assert metrics["macro_f1"] == 1.0
        assert metrics["correct"] == 6
        for label in ("Hot", "Warm", "Cold"):
            assert metrics["per_class"][label]["precision"] == 1.0
            assert metrics["per_class"][label]["recall"] == 1.0
            assert metrics["per_class"][label]["support"] == 2

    def test_classification_metrics_imperfect(self):
        metrics = classification_metrics(["Hot", "Hot", "Warm", "Cold"], ["Hot", "Warm", "Warm", "Warm"])
        assert metrics["accuracy"] == 0.5
        assert metrics["correct"] == 2
        assert metrics["per_class"]["Hot"]["precision"] == 1.0
        assert metrics["per_class"]["Hot"]["recall"] == 0.5
        assert metrics["per_class"]["Hot"]["f1"] == 0.6667
        assert metrics["per_class"]["Warm"]["precision"] == 0.3333
        assert metrics["per_class"]["Warm"]["recall"] == 1.0
        assert metrics["per_class"]["Warm"]["f1"] == 0.5
        assert metrics["per_class"]["Cold"]["f1"] == 0.0
        assert metrics["macro_f1"] == 0.3889

    def test_classification_metrics_empty(self):
        metrics = classification_metrics([], [])
        assert metrics["n"] == 0
        assert metrics["accuracy"] == 0.0
        assert metrics["macro_f1"] == 0.0

    def test_percentile(self):
        values = [10, 20, 30, 40]
        assert percentile([], 50) == 0.0
        assert percentile(values, 0) == 10.0
        assert percentile(values, 50) == 30.0
        assert percentile(values, 95) == 40.0
        assert percentile(values, 100) == 40.0

    def test_latency_stats(self):
        assert latency_stats([]) == {
            "count": 0,
            "avg_ms": 0.0,
            "p50_ms": 0.0,
            "p95_ms": 0.0,
            "max_ms": 0.0,
        }
        stats = latency_stats([10, 20, 30])
        assert stats["count"] == 3
        assert stats["avg_ms"] == 20.0
        assert stats["p50_ms"] == 20.0
        assert stats["p95_ms"] == 30.0
        assert stats["max_ms"] == 30.0

    def test_ratio(self):
        assert ratio(1, 2) == 0.5
        assert ratio(3, 4) == 0.75
        assert ratio(0, 0) == 0.0


class TestEvaluationHarness:
    def test_v2_guarded_passes_every_entry(self, app_env):
        report = run_evaluation(["v2_guarded"], write_reports=False, verbose=False)

        assert report["mock_mode"] is True
        assert report["mode"] == "mock"
        assert report["dataset"]["total"] == 46
        assert report["dataset"]["new_lead_entries"] == 41
        assert report["dataset"]["duplicate_entries"] == 5
        assert "report_paths" not in report
        assert report["caveats"]

        result = report["variants"]["v2_guarded"]
        assert result["entries_passed"] == 46
        assert result["pass_rate"] == 1.0
        assert result["failures"] == []
        assert result["classification"]["accuracy"] == 1.0
        assert result["classification"]["n"] == 39
        assert result["hot_recall"] == 1.0
        assert result["routing_accuracy"] == 1.0
        assert result["status_accuracy"] == 1.0
        assert result["field_accuracy"]["overall"] == 1.0
        assert result["guardrail_flag_accuracy"]["overall"] == 1.0
        assert result["duplicate_handling_accuracy"] == 1.0
        assert result["duplicate_cases"] == 5
        assert result["human_review_recall"] == 1.0
        assert result["human_review_cases"] == 7
        assert result["unsafe_automation_incidents"] == []
        assert result["llm"]["calls"] == 39
        assert result["llm"]["total_tokens"] > 0
        assert result["llm"]["estimated_cost_usd"] == 0.0
        assert result["latency"]["count"] == 46

        markdown = render_markdown(report)
        assert "# Evaluation Report" in markdown
        assert "MOCK" in markdown
        assert "Headline comparison" in markdown
        assert "v2_guarded" in markdown
        assert "Confusion matrix" in markdown
        assert "Caveats and limitations" in markdown

    def test_environment_is_restored_after_run(self, app_env):
        before = get_settings().database_url
        run_evaluation(["v2_guarded"], write_reports=False, verbose=False)
        assert get_settings().database_url == before
        assert "test_leads.db" in get_settings().database_url

    def test_v1_baseline_is_weaker_than_v2(self, app_env):
        report = run_evaluation(["v1_basic", "v2_guarded"], write_reports=False, verbose=False)
        v1 = report["variants"]["v1_basic"]
        v2 = report["variants"]["v2_guarded"]

        assert v1["pass_rate"] < v2["pass_rate"]
        assert v1["hot_recall"] < v2["hot_recall"]
        assert v1["routing_accuracy"] < v2["routing_accuracy"]
        assert len(v1["unsafe_automation_incidents"]) > 0
        assert v1["unsafe_automation_incidents"] == ["cold-01", "cold-02", "cold-03", "noisy-05"]
        assert v2["unsafe_automation_incidents"] == []
        assert v2["pass_rate"] == 1.0
        assert v1["llm"]["calls"] == v2["llm"]["calls"] == 39
        # v1 makes at least one unsafe automated contact; the guarded variant does not.
        assert len(v1["failures"]) > len(v2["failures"]) == 0
