"""Independent P1 metrics for the registered Phase 23 evaluation.

This module has no generation entry point. Import it only in the evaluator
that receives the complete, frozen development pool and annotations.
"""
from collections import Counter
from statistics import mean

from runtime.localization.ranking_forensics import intersects
from runtime.v12.pool import lines
from tools.v12.pool_audit import spans


def hits(rows, labels):
    return {i for i, label in enumerate(labels) if any(intersects(row, label) for row in rows)}


def pool_metrics(base, expanded, delta, ablations, candidates, fanout, labels):
    """Compute aggregate-only recovery and growth using the original label denominator."""
    if not labels or expanded[:len(base)] != base:
        raise ValueError("original denominator and candidate identity are required")
    baseline_hits = hits(base, labels)
    recovered = hits(expanded, labels) - baseline_hits
    denominator = len(labels)
    new_lines = len(lines(expanded) - lines(base))
    support = {index: set() for index in recovered}
    for row in delta["admitted"]:
        families = {proof["edge"]["family"] for proof in row["proofs"]}
        for index in hits(spans([row["span"]]), labels) & recovered:
            support[index].update(families)
    exclusive = Counter(next(iter(families)) for families in support.values() if len(families) == 1)
    shared = sum(len(families) > 1 for families in support.values())
    ceiling = hits(base + spans([r["span"] for r in candidates]), labels)
    fanout_pool = base + spans(fanout)
    return {"p0_recall": len(baseline_hits) / denominator, "p1_recall": (len(baseline_hits) + len(recovered)) / denominator,
            "positive_recall": len(hits([r for r in expanded if r["score"] > 0], labels)) / denominator,
            "recovered_labels": len(recovered), "exclusive_by_class": dict(exclusive), "shared": shared,
            "recovered_per_100_new_lines": 100 * len(recovered) / new_lines if new_lines else 0,
            "ablation_recall": {family: len(hits(spans(rows), labels)) / denominator for family, rows in ablations.items()},
            "fanout_recall": len(hits(fanout_pool, labels)) / denominator, "fanout_new_lines": len(lines(fanout_pool) - lines(base)),
            "diagnostic_uncapped_recall": len(ceiling) / denominator, "budget_lost_labels": len(ceiling - baseline_hits - recovered)}


def gate(rows):
    if len(rows) != 6:
        raise ValueError("six complete development results required")
    recall = mean(row["p1_recall"] for row in rows)
    return {"macro_recall": recall, "recall_gte_85pct": recall >= 0.85,
            "no_task_regression": all(row["p1_recall"] >= row["p0_recall"] for row in rows)}
