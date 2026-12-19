"""Explainable, fixed-weight ranking and evaluator-only localization metrics."""
from math import isfinite

WEIGHTS = {"D": .25, "T": .25, "A": .20, "F": .15, "P": .15}


def rank(slices, *, failure_signals=(), protocol_events=(), differences=(), weights=None):
    weights = dict(WEIGHTS if weights is None else weights)
    if set(weights) != set(WEIGHTS) or any(not isfinite(w) or w < 0 for w in weights.values()) or not sum(weights.values()):
        raise ValueError("invalid ranking weights")
    weights = {key: value / sum(weights.values()) for key, value in weights.items()}
    failed = set(failure_signals)
    violated = {signal for event in protocol_events if "VIOLATION" in event["type"] for signal in event["signals"]}
    different = set(differences)
    candidates = {}
    for sliced in slices:
        for location in sliced["locations"]:
            key = (location["path"], location["start_line"], location["end_line"])
            signals = set(location["signals"])
            features = {"D": 1 / (1 + location["depth"]),
                        "T": float(location["temporal"] and not location["uncertain"]),
                        "A": float(bool(signals & failed)),
                        "F": float(bool(signals & different)),
                        "P": float(bool(signals & violated))}
            if key not in candidates:
                candidates[key] = {"path": key[0], "start_line": key[1], "end_line": key[2],
                                   "features": features, "signals": sorted(signals), "reasons": location["reasons"][:]}
            else:
                row = candidates[key]
                row["features"] = {k: max(v, row["features"][k]) for k, v in features.items()}
                row["signals"] = sorted(set(row["signals"]) | signals)
                row["reasons"] = sorted(set(row["reasons"]) | set(location["reasons"]))
    for row in candidates.values():
        row["score"] = sum(weights[k] * row["features"][k] for k in weights)
    result = sorted(candidates.values(), key=lambda row: (-row["score"], row["path"], row["start_line"], row["end_line"]))
    for index, row in enumerate(result, 1):
        row["rank"] = index
    return result


def evaluate_ranking(ranking, relevant, total_rtl_lines):
    """Trusted evaluator only: relevant spans are independent annotations."""
    def intersects(a, b):
        return a["path"] == b["path"] and a["start_line"] <= b["end_line"] and b["start_line"] <= a["end_line"]
    hits = [i for i, row in enumerate(ranking, 1) if any(intersects(row, target) for target in relevant)]
    recalled = sum(any(intersects(row, target) for row in ranking) for target in relevant)
    lines = {(row["path"], n) for row in ranking for n in range(row["start_line"], row["end_line"]+1)}
    if total_rtl_lines <= 0 or not relevant:
        raise ValueError("annotation and source line denominator required")
    return {**{f"top_{k}": bool(hits and hits[0] <= k) for k in (1, 3, 5)},
            "reciprocal_rank": 1 / hits[0] if hits else 0,
            "relevant_rtl_recall": recalled / len(relevant),
            "search_space_reduction": max(0, 1 - len(lines) / total_rtl_lines),
            "ranked_lines": len(lines)}
