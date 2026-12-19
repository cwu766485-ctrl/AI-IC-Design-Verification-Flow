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


# Fixed, interpretable weights for the second development round. They are
# deliberately independent of any benchmark annotations or repair history.
CAUSAL_WEIGHTS = {
    "R3": {"distance": 0.30, "execution": 0.25, "confidence": 0.20, "temporal": 0.15, "control": 0.10},
    "R4": {
        "distance": 0.25,
        "execution": 0.20,
        "confidence": 0.15,
        "temporal": 0.10,
        "control": 0.10,
        "support": 0.15,
        "seed": 0.05,
    },
    "R5": {
        "distance": 0.20,
        "execution": 0.20,
        "confidence": 0.15,
        "temporal": 0.10,
        "control": 0.10,
        "support": 0.15,
        "seed": 0.10,
    },
}
STATIC_ADAPTIVE_WEIGHTS = {"distance": 0.35, "control": 0.20, "support": 0.25, "seed": 0.20}


def causal_rank(slices, seed_records, *, mode="R5", wave_available=True, recovery=()):
    """Rank dynamic paths and retain bounded static recovery paths.

    Support is measured across distinct seeds and evidence roles. An unknown
    sample does not count as an executed assignment or verified divergence.
    Static recovery is only an additional possibility, never positive dynamic evidence.
    """
    if mode not in CAUSAL_WEIGHTS or len(slices) != len(seed_records):
        raise ValueError("invalid causal ranking arguments")
    pool = {}
    for index, sliced in enumerate(slices):
        seed = seed_records[index]
        seen_times = [
            loc.get("first_time_fs")
            for loc in sliced["locations"]
            if loc.get("first_time_fs") is not None
        ]
        observation_span = (
            max(1, seed["time_fs"] - min(seen_times))
            if seed.get("time_fs") is not None and seen_times
            else None
        )
        for loc in sliced["locations"]:
            key = (loc["path"], loc["start_line"], loc["end_line"])
            row = pool.setdefault(
                key,
                {
                    "path": key[0],
                    "start_line": key[1],
                    "end_line": key[2],
                    "signals": set(),
                    "reasons": set(),
                    "kinds": set(),
                    "seed_indices": set(),
                    "groups": set(),
                    "features": {
                        "distance": 0.0,
                        "execution": 0.0,
                        "confidence": 0.0,
                        "temporal": 0.0,
                        "control": 0.0,
                        "seed": 0.0,
                    },
                    "first_observed_time_fs": None,
                    "dynamic_path": False,
                },
            )
            row["signals"].update(loc["signals"])
            row["reasons"].update(loc["reasons"])
            row["kinds"].update(loc["kinds"])
            row["seed_indices"].add(index)
            row["groups"].add(seed["group"])
            row["dynamic_path"] = True
            kinds = set(loc["kinds"])
            observations = loc.get("observations", 0)
            arcs = max(1, loc.get("arcs", 1))
            control = bool(kinds & {"CONTROL", "RESET", "ENABLE", "HOLD"})
            observed = loc.get("first_time_fs")
            if observed is not None:
                row["first_observed_time_fs"] = (
                    observed
                    if row["first_observed_time_fs"] is None
                    else min(observed, row["first_observed_time_fs"])
                )
            execution = (
                min(1.0, (loc.get("active_writes", 0) + loc.get("holds", 0)) / arcs)
                if observations
                else 0.0
            )
            temporal = float(loc["temporal"] and observations > 0)
            # For a genuine observed anomaly, prefer the measured portion of
            # its causal path near the anomaly, scaled by this slice's time span.
            if (
                seed["group"] in {"protocol", "divergence"}
                and observation_span
                and loc.get("last_time_fs") is not None
            ):
                distance = abs(seed["time_fs"] - loc["last_time_fs"]) / observation_span
                temporal *= 0.5 + 0.5 / (1 + distance)
            control_value = (
                float(control)
                if not wave_available
                else float(control) * (0.5 + 0.5 * float(observations > 0 and loc["certain_arcs"] > 0))
            )
            features = {
                "distance": 1 / (1 + loc["depth"]),
                "execution": execution,
                "confidence": loc.get("certain_arcs", 0) / arcs if observations else 0.0,
                "temporal": temporal,
                "control": control_value,
                "seed": seed["strength"],
            }
            for name, value in features.items():
                row["features"][name] = max(row["features"][name], value)
    # Use a static cone to recover candidate locations cut by uncertain CDC,
    # guards, temporal depth or missing wave samples. A recovered path is weaker.
    if mode in {"R4", "R5"}:
        for index, sliced in enumerate(recovery):
            seed = seed_records[index]
            for loc in sliced["locations"]:
                key = (loc["path"], loc["start_line"], loc["end_line"])
                row = pool.setdefault(
                    key,
                    {
                        "path": key[0],
                        "start_line": key[1],
                        "end_line": key[2],
                        "signals": set(),
                        "reasons": set(),
                        "kinds": set(),
                        "seed_indices": set(),
                        "groups": set(),
                        "features": {
                            "distance": 0.0,
                            "execution": 0.0,
                            "confidence": 0.0,
                            "temporal": 0.0,
                            "control": 0.0,
                            "seed": 0.0,
                        },
                        "first_observed_time_fs": None,
                        "dynamic_path": False,
                    },
                )
                row["signals"].update(loc["signals"])
                row["kinds"].update(loc["kinds"])
                row["seed_indices"].add(index)
                row["groups"].add(seed["group"])
                row["features"]["distance"] = max(row["features"]["distance"], 0.8 / (1 + loc["depth"]))
                row["features"]["seed"] = max(row["features"]["seed"], seed["strength"])
                if set(loc["kinds"]) & {"CONTROL", "RESET", "ENABLE", "HOLD"}:
                    row["features"]["control"] = 1.0
                if not row["dynamic_path"]:
                    row["reasons"].add("static recovery of bounded or unobserved dependency")
    weights = STATIC_ADAPTIVE_WEIGHTS if mode == "R5" and not wave_available else CAUSAL_WEIGHTS[mode]
    group_count = max(1, len({seed["group"] for seed in seed_records}))
    for row in pool.values():
        row["features"]["support"] = (
            0.5 * min(1.0, len(row["seed_indices"]) / max(1, len(seed_records)))
            + 0.5 * len(row["groups"]) / group_count
        )
        row["score"] = sum(weight * row["features"][name] for name, weight in weights.items())
        if row["kinds"] == {"DECLARATION"}:
            row["score"] *= 0.55
        if not row["dynamic_path"]:
            row["score"] *= 0.85
        for key in ("signals", "reasons", "kinds", "seed_indices", "groups"):
            row[key] = sorted(row[key])
    result = sorted(
        pool.values(), key=lambda row: (-row["score"], row["path"], row["start_line"], row["end_line"])
    )
    for index, row in enumerate(result, 1):
        row["rank"] = index
    return result
