"""Pure-Python evaluation metrics.

No third-party dependency is used: precision/recall/F1, confusion matrices
and latency percentiles are simple enough to compute directly, and keeping the
formulas here makes every number in the report easy to audit.
"""

from __future__ import annotations

from typing import Any, Sequence

CATEGORY_LABELS = ["Hot", "Warm", "Cold"]


def confusion_matrix(
    expected: Sequence[str],
    actual: Sequence[str],
    labels: Sequence[str] = CATEGORY_LABELS,
) -> dict[str, dict[str, int]]:
    """Return ``matrix[expected_label][actual_label] = count``."""
    matrix: dict[str, dict[str, int]] = {
        expected_label: {actual_label: 0 for actual_label in labels} for expected_label in labels
    }
    for exp, act in zip(expected, actual):
        if exp in matrix:
            row = matrix[exp]
            row[act if act in row else "unmapped"] = row.get(act if act in row else "unmapped", 0) + 1
    return matrix


def _safe_divide(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else 0.0


def classification_metrics(
    expected: Sequence[str],
    actual: Sequence[str],
    labels: Sequence[str] = CATEGORY_LABELS,
) -> dict[str, Any]:
    """Compute accuracy, confusion matrix and per-class precision/recall/F1."""
    matrix = confusion_matrix(expected, actual, labels)
    total = len(expected)
    correct = sum(1 for exp, act in zip(expected, actual) if exp == act)

    per_class: dict[str, dict[str, float | int]] = {}
    for label in labels:
        true_positive = matrix.get(label, {}).get(label, 0)
        false_negative = sum(
            matrix.get(label, {}).get(other, 0) for other in matrix.get(label, {}) if other != label
        )
        false_positive = sum(
            matrix.get(other, {}).get(label, 0) for other in matrix if other != label
        )
        precision = _safe_divide(true_positive, true_positive + false_positive)
        recall = _safe_divide(true_positive, true_positive + false_negative)
        f1 = _safe_divide(2 * precision * recall, precision + recall)
        support = sum(matrix.get(label, {}).values())
        per_class[label] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": support,
        }

    macro_f1 = round(sum(per_class[label]["f1"] for label in labels) / len(labels), 4) if labels else 0.0
    return {
        "n": total,
        "accuracy": round(_safe_divide(correct, total), 4),
        "correct": correct,
        "macro_f1": macro_f1,
        "per_class": per_class,
        "confusion_matrix": matrix,
    }


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile (p in 0..100). Returns 0.0 for empty input."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, int(round((p / 100.0) * (len(ordered) - 1)))))
    return float(ordered[rank])


def latency_stats(values_ms: Sequence[float]) -> dict[str, float]:
    """Summarise request latencies in milliseconds."""
    if not values_ms:
        return {"count": 0, "avg_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
    ordered = sorted(values_ms)
    return {
        "count": len(ordered),
        "avg_ms": round(sum(ordered) / len(ordered), 2),
        "p50_ms": round(percentile(ordered, 50), 2),
        "p95_ms": round(percentile(ordered, 95), 2),
        "max_ms": round(ordered[-1], 2),
    }


def ratio(correct: int, total: int) -> float:
    return round(_safe_divide(correct, total), 4)
