"""Evaluator-only diagnostics for already frozen candidate rankings."""

from collections import Counter, defaultdict
from statistics import mean
import hashlib
import json

from runtime.localization.suspicious_rtl import CAUSAL_WEIGHTS, STATIC_ADAPTIVE_WEIGHTS


def key(row):
    return row["path"], row["start_line"], row["end_line"]


def intersects(a, b):
    return (
        a["path"] == b["path"] and a["start_line"] <= b["end_line"] and b["start_line"] <= a["end_line"]
    )


def signal_statistics(graph, ranking):
    targets = defaultdict(set)
    for edge in graph.edges:
        if edge["source"] != edge["target"]:
            targets[edge["source"]].add(edge["target"])
    use = Counter(signal for row in ranking for signal in set(row["signals"]))
    return {
        signal: {"fanout": len(targets[signal]), "candidate_frequency": count}
        for signal, count in use.items()
    }


def span_groups(graph, ranking):
    """Map exact spans to owning assignment/guard and process metadata, if indexed."""
    by_span = defaultdict(list)
    for assignment in graph.constructs:
        if assignment["kind"] != "ASSIGNMENT" or not assignment.get("source"):
            continue
        source = assignment["source"]
        group = {
            "assignment": key(source),
            "process": assignment.get("process"),
            "module": sorted({target.rsplit(".", 1)[0] for target in assignment["targets"]}),
        }
        by_span[key(source)].append(group)
        for guard in assignment.get("guards", []):
            if guard.get("source"):
                by_span[key(guard["source"])].append(group)
    return {key(row): by_span[key(row)] for row in ranking}


def summarize(ranking, relevant, stats, groups, wave, initial, single):
    weights = CAUSAL_WEIGHTS["R5"] if wave else STATIC_ADAPTIVE_WEIGHTS
    pos = [row for row in ranking if any(intersects(row, target) for target in relevant)]
    neg = [row for row in ranking if not any(intersects(row, target) for target in relevant)]
    high = sorted((row["fanout"] for row in stats.values()))
    threshold = max(1, high[int(0.9 * (len(high) - 1))]) if high else 1
    common_threshold = max(1, len(ranking) * 0.1)

    def detail(row):
        multiplier = (0.55 if row["kinds"] == ["DECLARATION"] else 1) * (
            0.85 if not row["dynamic_path"] else 1
        )
        signals = [stats[name] for name in row["signals"] if name in stats]
        group = groups.get(key(row), [])
        return {
            "candidate_id": hashlib.sha256(json.dumps(key(row)).encode()).hexdigest()[:16],
            "rank": row["rank"],
            "score": row["score"],
            "features": row["features"],
            "contributions": {
                f: weight * row["features"][f] * multiplier for f, weight in weights.items()
            },
            "high_fanout_fraction": mean(s["fanout"] >= threshold for s in signals) if signals else 0,
            "common_signal_fraction": (
                mean(s["candidate_frequency"] >= common_threshold for s in signals) if signals else 0
            ),
            "fanout_max": max((s["fanout"] for s in signals), default=0),
            "group_count": len(group),
            "dynamic": row["dynamic_path"],
            "packet_hit": any(intersects(row, span) for span in initial),
        }

    distributions = {}
    for f in ranking[0]["features"]:
        p = [r["features"][f] for r in pos]
        n = [r["features"][f] for r in neg]
        distributions[f] = {
            "positive_mean": mean(p) if p else None,
            "negative_mean": mean(n) if n else None,
            "auc": mean(1 if a > b else 0.5 if a == b else 0 for a in p for b in n) if p and n else None,
        }
    scores = Counter(row["score"] for row in ranking)
    first = detail(pos[0]) if pos else None
    if first:
        tied = [r["rank"] for r in ranking if r["score"] == pos[0]["score"]]
        first["tie_rank_interval"] = [min(tied), max(tied)]
    wrong = [detail(row) for row in neg[:10]]
    # Assignment/guard ownership is a proxy when historical graphs lack process IDs.
    owners = []
    for row in ranking[:10]:
        found = groups.get(key(row), [])
        owners.append(
            tuple(sorted({str(g["process"] or g["assignment"]) for g in found})) or (str(key(row)),)
        )
    return {
        "candidate_count": len(ranking),
        "first": first,
        "wrong_top10": wrong,
        "score_gap": wrong[0]["score"] - first["score"] if first and wrong else None,
        "features": distributions,
        "tie_fraction": sum(n for n in scores.values() if n > 1) / len(ranking),
        "top10_group_repeat": 1 - len(set(owners)) / len(owners),
        "process_metadata_available": any(g["process"] for values in groups.values() for g in values),
        "top10_high_fanout": mean(detail(row)["high_fanout_fraction"] for row in ranking[:10]),
        "top10_common_signal": mean(detail(row)["common_signal_fraction"] for row in ranking[:10]),
        "static_only_mean": (
            mean(r["score"] for r in ranking if not r["dynamic_path"])
            if any(not r["dynamic_path"] for r in ranking)
            else None
        ),
        "dynamic_mean": (
            mean(r["score"] for r in ranking if r["dynamic_path"])
            if any(r["dynamic_path"] for r in ranking)
            else None
        ),
        "single_rank": next(
            (r["rank"] for r in single if any(intersects(r, t) for t in relevant)), None
        ),
        "initial_hit": any(intersects(span, target) for span in initial for target in relevant),
        "fanout_threshold": threshold,
    }
