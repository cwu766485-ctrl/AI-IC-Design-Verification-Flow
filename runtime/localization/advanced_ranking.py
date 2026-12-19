"""Fixed-pool specificity, anomaly, fusion and hierarchical ranking.

No evaluator data is accepted: all inputs derive from sealed public analysis.
"""

from collections import Counter, defaultdict
from math import sqrt
from statistics import mean
import hashlib
import json

from runtime.localization.suspicious_rtl import causal_rank, rank, WEIGHTS
from runtime.localization.ranking_forensics import key, signal_statistics, span_groups
from runtime.phase9_offline import keyword_ranking, waveform_baseline

# A single preregistered configuration; no per-task selection.
R6_WEIGHTS = {
    "distance": 0.25,
    "specificity": 0.25,
    "independent_support": 0.20,
    "local_control": 0.15,
    "module_specificity": 0.10,
    "seed": 0.05,
}
RRF_K = 60
SEED_SIMILARITY = 0.75
POLICY = {"ranking_mode": "R9", "evidence_mode": "E4", "seed_limit": 24, "dynamic_control": True}


def independent_groups(slices):
    cones = [set(key(row) for row in sliced["locations"]) for sliced in slices]
    parents = list(range(len(cones)))

    def find(i):
        while parents[i] != i:
            i = parents[i]
        return i

    for i, first in enumerate(cones):
        for j in range(i):
            second = cones[j]
            union = first | second
            if union and len(first & second) / len(union) >= SEED_SIMILARITY:
                parents[find(i)] = find(j)
    return [find(i) for i in range(len(cones))]


def sorted_rows(pool, scores, features=None):
    result = []
    for span, row in pool.items():
        value = scores.get(span, 0.0)
        result.append({**row, "score": value, "ranking_features": (features or {}).get(span, {})})
    result.sort(key=lambda r: (-r["score"], *key(r)))
    for index, row in enumerate(result, 1):
        row["rank"] = index
    return result


def complete(pool, ranking):
    return sorted_rows(pool, {key(r): r["score"] for r in ranking})


def specificity_rows(pool, graph, slices):
    stats = signal_statistics(graph, list(pool.values()))
    groups = independent_groups(slices)
    total_groups = max(1, len(set(groups)))
    owners = span_groups(graph, list(pool.values()))
    target_scopes = defaultdict(set)
    for edge in graph.edges:
        target_scopes[edge["source"]].add(edge["target"].rsplit(".", 1)[0])
    scores = {}
    features = {}
    for span, row in pool.items():
        signals = [s for s in set(row["signals"]) if s in stats]
        # Penalize repeated support, not the presence of a shared control. The
        # maximum protects a localized data or control dependency among aliases.
        specificity = max(
            (
                1
                / sqrt(
                    (1 + stats[s]["fanout"])
                    * (1 + stats[s]["candidate_frequency"] / max(1, len(pool)) * 10)
                )
                for s in signals
            ),
            default=0.0,
        )
        module_specificity = max((1 / sqrt(max(1, len(target_scopes[s]))) for s in signals), default=0.0)
        support = len({groups[i] for i in row["seed_indices"]}) / total_groups
        owner_scopes = {scope for group in owners[span] for scope in group["module"]}
        local = any(s.rsplit(".", 1)[0] in owner_scopes for s in signals)
        f = {
            "distance": row["features"]["distance"],
            "specificity": specificity,
            "independent_support": support * specificity,
            "local_control": row["features"]["control"] * (1 if local else 0.5),
            "module_specificity": module_specificity,
            "seed": row["features"]["seed"],
        }
        scores[span] = sum(R6_WEIGHTS[k] * v for k, v in f.items())
        features[span] = {**f, "raw_independent_support": support}
    return sorted_rows(pool, scores, features), owners


def observed_anomalies(debug):
    """Use only actual violation events, aligned differences and public failure associations."""
    reverse = {value: name for name, value in debug.aliases.items()}
    events = []
    cutoff = getattr(debug, "observed_failure_time_fs", debug.time_fs)
    for event in debug.protocol_events:
        if "VIOLATION" not in event["type"]:
            continue
        if cutoff is not None and event["time_fs"] > cutoff:
            continue
        events.append(
            {
                "type": event["type"],
                "signals": [reverse.get(s, s) for s in event["signals"]],
                "time_fs": event["time_fs"],
                "basis": "public protocol contract",
            }
        )
    for diff in debug.differences:
        if cutoff is None or diff["time_fs"] <= cutoff:
            events.append(
                {
                    "type": "FIRST_DIVERGENCE",
                    "signals": [diff["signal"]],
                    "time_fs": diff["time_fs"],
                    "basis": "aligned public reference",
                }
            )
    # A public assertion explicitly naming a signal is a failure association.
    # Inferred timeout symptoms are not proof that a particular hold is erroneous.
    for seed in debug.seed_records:
        if seed["group"] == "assertion" and seed["reason"] in {
            "explicit failure signal",
            "hierarchical failure reference",
        }:
            events.append(
                {
                    "type": "EXPLICIT_FAILURE_SIGNAL",
                    "signals": [seed["signal"]],
                    "time_fs": seed["time_fs"],
                    "basis": "public checker failure",
                }
            )
    from runtime.waveform.anomaly import configured_anomalies

    events.extend(configured_anomalies(debug))
    return sorted(
        events, key=lambda e: (e["time_fs"] is None, e["time_fs"] or 0, e["type"], e["signals"])
    )


def anomaly_rows(pool, r6, events, slices, records):
    fallback = {key(row): row["score"] for row in r6}
    anomaly_by_signal = defaultdict(list)
    for event in events:
        for name in event["signals"]:
            anomaly_by_signal[name].append(event)
    spans_by_seed = []
    locations_by_seed = [{key(loc): loc for loc in sliced["locations"]} for sliced in slices]
    for sliced in slices:
        times = [
            value
            for loc in sliced["locations"]
            for value in (loc.get("first_time_fs"), loc.get("last_time_fs"))
            if value is not None
        ]
        spans_by_seed.append(max(times) - min(times) if times else 0)
    scores = {}
    features = {}
    for span, row in pool.items():
        matched = [event for signal in row["signals"] for event in anomaly_by_signal[signal]]
        # Path-linked seed evidence is weaker than an exact observed signal.
        linked = [
            event for i in row["seed_indices"] for event in anomaly_by_signal[records[i]["signal"]]
        ]
        earliest = min(
            (event["time_fs"] for event in matched + linked if event["time_fs"] is not None),
            default=None,
        )
        temporal = 0.0
        distance_fs = None
        # Attribute the time only to a slice seeded at this particular event.
        for i in row["seed_indices"]:
            loc = locations_by_seed[i].get(span, {})
            for event in anomaly_by_signal[records[i]["signal"]]:
                at = event["time_fs"]
                observed = loc.get("last_time_fs")
                if at is None or records[i].get("time_fs") != at or observed is None or observed > at:
                    continue
                scale = spans_by_seed[i]
                distance = at - observed
                confidence = 1 / (1 + distance / scale) if scale else float(distance == 0)
                if confidence > temporal:
                    temporal, distance_fs = confidence, distance
                    earliest = at
        direct = float(bool(matched))
        path = float(bool(linked))
        evidence = max(direct, 0.5 * path)
        # With no anomaly evidence, exactly the R6 fallback; execution alone
        # and ordinary stalls/FSM transitions cannot supply positive suspicion.
        score = (
            fallback[span]
            if evidence == 0
            else 0.5 * fallback[span]
            + 0.35 * evidence
            + 0.10 * temporal
            + 0.05 * row["features"]["confidence"]
        )
        scores[span] = score
        features[span] = {
            "direct": direct,
            "path": path,
            "temporal_distance": temporal,
            "confidence": row["features"]["confidence"],
            "anomaly_types": sorted({e["type"] for e in matched + linked}),
            "first_anomaly_fs": earliest,
            "distance_fs": distance_fs,
            "evidence_status": "OBSERVED" if evidence else "UNKNOWN",
        }
    return sorted_rows(pool, scores, features)


def fuse(pool, rankings):
    scores = defaultdict(float)
    seen = set()
    evidence = {}
    for ranking in rankings:
        for row in ranking:
            f = row.get("ranking_features", {})
            if f.get("evidence_status") == "OBSERVED":
                evidence[key(row)] = f
        # Identical fallback rankings are one information source, not two.
        # This matters when R7 has no grounded anomaly and equals R6.
        signature = tuple(key(row) for row in ranking if key(row) in pool)
        if not signature or signature in seen:
            continue
        seen.add(signature)
        for index, span in enumerate(signature, 1):
            scores[span] += 1 / (RRF_K + index)
    scale = len(seen) / (RRF_K + 1) if seen else 1
    details = {
        span: {**evidence.get(span, {}), "reciprocal_rank_sum": value, "distinct_component_count": len(seen)}
        for span, value in scores.items()
    }
    return sorted_rows(pool, {span: value / scale for span, value in scores.items()}, details)


def hierarchical(pool, fused, owners):
    """Diversify existing precise spans by actual process and assignment ownership."""
    module_scores = {}
    block_scores = {}
    grouping = {}
    for row in fused:
        span = key(row)
        candidates = owners[span]
        # Multi-owner guards give a stable primary process; unmapped spans
        # remain individual groups rather than fabricated block ownership.
        group = (
            min(candidates, key=lambda g: (str(g["process"]), str(g["assignment"])))
            if candidates
            else None
        )
        module = tuple(group["module"]) if group and group["module"] else (row["path"],)
        block = (module, group["process"]) if group and group["process"] is not None else (module, span)
        grouping[span] = (module, block)
        module_scores[module] = max(module_scores.get(module, 0.0), row["score"])
        block_scores[block] = max(block_scores.get(block, 0.0), row["score"])
    queues = defaultdict(list)
    for row in fused:
        queues[grouping[key(row)][1]].append(row)
    module_count = Counter()
    block_count = Counter()
    result = []
    # Only the head of each block is eligible. The fixed repetition penalty
    # diversifies the prefix while retaining every original source span.
    while queues:

        def priority(block):
            row = queues[block][0]
            module, _ = grouping[key(row)]
            score = (0.6 * row["score"] + 0.2 * module_scores[module] + 0.2 * block_scores[block]) / (
                (1 + block_count[block]) * sqrt(1 + module_count[module])
            )
            return -score, *key(row)

        block = min(queues, key=priority)
        row = queues[block].pop(0)
        module, _ = grouping[key(row)]
        score = (0.6 * row["score"] + 0.2 * module_scores[module] + 0.2 * block_scores[block]) / (
            (1 + block_count[block]) * sqrt(1 + module_count[module])
        )
        result.append(
            {
                **row,
                "score": score,
                "rank": len(result) + 1,
                "ranking_features": {
                    **row.get("ranking_features", {}),
                    "fused_score": row["score"],
                    "module_score": module_scores[module],
                    "block_score": block_scores[block],
                    "preceding_block_count": block_count[block],
                },
            }
        )
        block_count[block] += 1
        module_count[module] += 1
        if not queues[block]:
            del queues[block]
    return result


def ranking_suite(debug):
    r5 = causal_rank(
        debug.slices,
        debug.seed_records,
        mode="R5",
        wave_available=bool(debug.wave),
        recovery=debug.static_slices,
    )
    pool = {key(row): row for row in r5}
    static = rank(debug.static_slices, failure_signals=debug.seeds)
    distance = rank(debug.slices, weights={"D": 1, "T": 0, "A": 0, "F": 0, "P": 0})
    reverse = {value: name for name, value in debug.aliases.items()}
    protocol = [
        {**e, "signals": [reverse.get(name, name) for name in e["signals"]]}
        for e in debug.protocol_events
        if "VIOLATION" in e["type"]
    ]
    r2 = rank(
        [*debug.slices, *debug.static_slices],
        failure_signals=debug.seeds,
        protocol_events=protocol,
        differences=[d["signal"] for d in debug.differences],
    )
    # R0 maps lexical line scores to existing spans, without creating any new span.
    keywords = defaultdict(dict)
    for row in keyword_ranking(debug.root, debug.config, debug.failure):
        keywords[row["path"]][row["start_line"]] = row["score"]
    lexical = {
        span: max((keywords[span[0]].get(i, 0) for i in range(span[1], span[2] + 1)), default=0)
        for span in pool
    }
    maximum = max(lexical.values(), default=1) or 1
    r6, owners = specificity_rows(pool, debug.graph, debug.static_slices)
    anomalies = observed_anomalies(debug)
    r7 = anomaly_rows(pool, r6, anomalies, debug.slices, debug.seed_records)
    # Components abstain outside their actual cone, rather than adding false tied evidence.
    single_static = rank(debug.static_slices[:1], failure_signals=debug.seeds[:1])
    single_temporal = causal_rank(
        debug.slices[:1],
        debug.seed_records[:1],
        wave_available=bool(debug.wave),
        recovery=debug.static_slices[:1],
    )
    wave = waveform_baseline(
        rank(debug.static_slices, weights={"D": 1, "T": 0, "A": 0, "F": 0, "P": 0}),
        debug.wave,
        debug.clocks,
        debug.aliases,
        debug.time_fs,
    )
    anomaly_component = [row for row in r7 if row["ranking_features"]["evidence_status"] == "OBSERVED"]
    components = [single_static, single_temporal, r5, r6, r7]
    if anomaly_component:
        components.append(anomaly_component)
    r8 = fuse(pool, components)
    r9 = hierarchical(pool, r8, owners)
    r3 = causal_rank(debug.slices, debug.seed_records, mode="R3", wave_available=bool(debug.wave))
    r4 = causal_rank(
        debug.slices,
        debug.seed_records,
        mode="R4",
        wave_available=bool(debug.wave),
        recovery=debug.static_slices,
    )
    random_scores = {
        span: int(hashlib.sha256(json.dumps(span).encode()).hexdigest(), 16) / (2**256) for span in pool
    }
    return (
        {
            "R0": sorted_rows(pool, {span: v / maximum for span, v in lexical.items()}),
            "R1": complete(pool, static),
            "R2": complete(pool, r2),
            "R3": complete(pool, r3),
            "R4": complete(pool, r4),
            "R5": r5,
            "R6": r6,
            "R7": r7,
            "R8": r8,
            "R9": r9,
            "distance": complete(pool, distance),
            "random": sorted_rows(pool, random_scores),
            "wave_activity": complete(pool, wave),
            "single_static": complete(pool, single_static),
            "single_temporal": complete(pool, single_temporal),
            "anomaly_component": complete(pool, anomaly_component),
            "specificity_off": sorted_rows(
                pool,
                {
                    key(row): sum(
                        R6_WEIGHTS[k]
                        * (
                            1.0
                            if k in {"specificity", "module_specificity"}
                            else (
                                row["ranking_features"]["raw_independent_support"]
                                if k == "independent_support"
                                else row["ranking_features"][k]
                            )
                        )
                        for k in R6_WEIGHTS
                    )
                    for row in r6
                },
            ),
        },
        anomalies,
        owners,
    )
