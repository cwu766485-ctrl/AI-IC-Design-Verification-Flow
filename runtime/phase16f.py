"""Generate and freeze public third-round rankings, then evaluate separately."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import resource
from statistics import mean
import subprocess
import time

from runtime.evidence.context_budget import cost
from runtime.evidence.evidence_packet import rtl_candidates
from runtime.evidence.log_compactor import compact
from runtime.hardware_debug import HardwareDebug
from runtime.localization.advanced_ranking import POLICY, complete
from runtime.localization.ranking_forensics import key, intersects
from runtime.localization.suspicious_rtl import causal_rank, evaluate_ranking
from runtime.localization.temporal_slice import TemporalSlicer
from runtime.phase16 import read, digest


def canonical_sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def code_hashes():
    root = Path(__file__).resolve().parents[1]
    # Bind all runtime source, including graph/evidence/waveform implementations.
    return {p.relative_to(root).as_posix(): digest(p) for p in sorted((root / "runtime").rglob("*.py"))}


def items_from(reply):
    if "replies" in reply:
        return [item for row in reply["replies"] for item in items_from(row)]
    if "packet" in reply:
        return reply["packet"]["items"]
    return reply.get("items", [])


def exact_delivery(debug, reply):
    citations = []
    checks = 0
    errors = 0
    for item in items_from(reply):
        identifier = item["id"]
        kind = item["kind"]
        if kind == "RTL":
            checks += 1
            try:
                ref = debug.store.resolve(identifier)
                if ref != item["content"]["citation"]:
                    raise ValueError("nonexact RTL citation")
                citations.append(ref)
            except (KeyError, ValueError, OSError):
                errors += 1
        elif kind in {"WAVE", "WAVE_SAMPLE"}:
            checks += 1
            try:
                refs = debug.wave_references[identifier]
                if not refs:
                    raise ValueError("missing wave reference")
                for ref in refs:
                    debug.store.resolve(ref)
            except (KeyError, ValueError, OSError):
                errors += 1
        elif identifier in debug.store.references:
            checks += 1
            try:
                ref = debug.store.resolve(identifier)
                if kind == "CITATION" and ref != item["content"]:
                    raise ValueError("nonexact source citation")
            except (KeyError, ValueError, OSError):
                errors += 1
        elif kind in {"FAILURE", "SPEC", "LOG_CONTEXT", "CITATION"}:
            errors += 1
            checks += 1
    return {
        "bytes": cost(reply),
        "citations": citations,
        "citation_checks": checks,
        "citation_failures": errors,
    }


def replay(debug, ranking, mode, shared, *, limit=200):
    debug.ranking = ranking
    debug.config = {**debug.config, "evidence_mode": mode}
    debug.candidates = shared + rtl_candidates(debug.store, ranking[:limit])
    debug.init_delivery_state()
    started = time.monotonic()
    one = debug.query({"action": "investigate", "budget": 12000})
    a = exact_delivery(debug, one)
    two = debug.query({"action": "evidence", "level": "L2"})
    b = exact_delivery(debug, two)
    three = debug.query(
        {"action": "expand", "method": "get_ranked_suspects", "args": {"offset": 200, "limit": 100}}
    )
    c = exact_delivery(debug, three)
    return {
        "queries": [a, b, c],
        "runtime_seconds": time.monotonic() - started,
        "candidate_limit": limit,
        "mapped_rtl_candidates": sum(i["kind"] == "RTL" for i in debug.candidates),
        "clipped_ranked_spans": sum(r["end_line"] - r["start_line"] > 15 for r in ranking[:limit]),
    }


def generate_task(task, baseline, output, cache):
    name = task["challenge_id"]
    cfg_path = Path(task["hardware_config"])
    root = Path(task["source_trial"]) / "packet"
    if (
        digest(cfg_path) != task["hardware_config_sha256"]
        or digest(root / "challenge.json") != task["packet_sha256"]
    ):
        raise ValueError("public input/configuration changed")
    cfg = {**read(cfg_path), **POLICY}
    started = time.monotonic()
    debug = HardwareDebug(root, cfg, cache_dir=cache)
    suite = debug.ranking_suite
    previous = read(baseline / f"{name}-observations.json")
    if suite["R5"] != previous["ranks"]["R5"]:
        raise ValueError("R5 ranking changed relative to frozen baseline")
    pool = {key(row): row for row in suite["R5"]}
    for method, rows in suite.items():
        if len(rows) != len(pool) or set(key(row) for row in rows) != set(pool):
            raise ValueError("candidate pool mismatch: " + method)
    off = TemporalSlicer(debug.graph, debug.wave, debug.clocks, debug.aliases, dynamic_control=False)
    off_slices = [
        off.slice(seed["signal"], seed["time_fs"], **debug.slice_limits) for seed in debug.seed_records
    ]
    suite["dynamic_control_off"] = complete(
        pool,
        causal_rank(
            off_slices,
            debug.seed_records,
            mode="R5",
            wave_available=bool(debug.wave),
            recovery=debug.static_slices,
        ),
    )
    suite["static_only_R5"] = complete(
        pool,
        causal_rank(
            debug.static_slices,
            debug.seed_records,
            mode="R5",
            wave_available=False,
            recovery=debug.static_slices,
        ),
    )
    analysis_seconds = time.monotonic() - started
    shared = [i for i in debug.candidates if i["kind"] != "RTL"]
    packets = {}
    for i in range(10):
        name_mode = f"R{i}"
        packets[f"{name_mode}/E4"] = replay(debug, suite[name_mode], "E4", shared)
    for i in range(4):
        mode = f"E{i}"
        packets[f"R9/{mode}"] = replay(debug, suite["R9"], mode, shared)
    packets["R5/E0"] = replay(debug, suite["R5"], "E0", shared)
    packets["R9/E4-limit500"] = replay(debug, suite["R9"], "E4", shared, limit=500)
    total = sum(
        len((root / "source" / path).read_text(errors="replace").splitlines())
        for path in cfg["compile"]["rtl_files"]
    )
    if total != previous["total_lines"]:
        raise ValueError("RTL denominator changed")
    compression = 1 - cost(compact(debug.store)) / (root / "failure.log").stat().st_size
    output_data = {
        "task": name,
        "policy": POLICY,
        "analysis_config_sha256": canonical_sha(cfg),
        "hardware_config_sha256": digest(cfg_path),
        "packet_sha256": digest(root / "challenge.json"),
        "input_hashes": debug.challenge["inputs"],
        "total_lines": total,
        "rankings": suite,
        "packets": packets,
        "compression": {"compression_ratio": compression},
        "anomalies": dict(__import__("collections").Counter(e["type"] for e in debug.anomalies)),
        "waveform": bool(debug.wave),
        "analysis_seconds": analysis_seconds,
        "runtime_seconds": time.monotonic() - started,
        "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "analysis_breakdown": debug.analysis_breakdown,
    }
    (output / f"{name}.json").write_text(json.dumps(output_data))
    return name


def rank_metrics(ranking, labels, total):
    result = evaluate_ranking(ranking, labels, total)
    first = next(
        (i for i, row in enumerate(ranking, 1) if any(intersects(row, target) for target in labels)),
        None,
    )
    result.update(
        {f"top_{k}": bool(first and first <= k) for k in (10, 20, 50)},
        first_rank=first,
        candidate_pool_size=len(ranking),
    )
    return result


def packet_metrics(data, labels, total):
    seen = set()
    useful = set()
    payload = duplicates = useful_bytes = 0
    first = None
    initial_recall = 0.0
    hit2 = False
    all_spans = []
    errors = checks = 0
    for index, query in enumerate(data["queries"], 1):
        spans = []
        for ref in query["citations"]:
            span = {**ref, "path": ref["path"].removeprefix("source/")}
            spans.append(span)
            for line, text in enumerate(ref["excerpt"].split("\n"), ref["start_line"]):
                k = (span["path"], line)
                size = len(text.encode())
                payload += size
                if k in seen:
                    duplicates += size
                seen.add(k)
                if k not in useful and any(
                    target["path"] == k[0] and target["start_line"] <= line <= target["end_line"]
                    for target in labels
                ):
                    useful.add(k)
                    useful_bytes += size
        hit = any(intersects(span, target) for span in spans for target in labels)
        if first is None and hit:
            first = index
        all_spans.extend(spans)
        if index == 1:
            initial_recall = evaluate_ranking(spans, labels, total)["relevant_rtl_recall"]
        if index == 2:
            hit2 = first is not None
            two_recall = evaluate_ranking(all_spans, labels, total)["relevant_rtl_recall"]
            initial_two_payload = payload
            initial_two_duplicates = duplicates
            initial_two_useful = useful_bytes
        errors += query["citation_failures"]
        checks += query["citation_checks"]
    return {
        "initial_hit": first == 1,
        "initial_recall": initial_recall,
        "hit_within_two": hit2,
        "two_query_recall": two_recall,
        "first_relevant_query": first,
        "redundancy": initial_two_duplicates / max(1, initial_two_payload),
        "useful_rtl_bytes": initial_two_useful,
        "rtl_bytes": initial_two_payload,
        "initial_bytes": data["queries"][0]["bytes"],
        "total_serialized_bytes": sum(q["bytes"] for q in data["queries"][:2]),
        "fallback_bytes": data["queries"][2]["bytes"],
        "fallback_hit": first == 3,
        "citation_failures": errors,
        "citation_checks": checks,
        "runtime_seconds": data["runtime_seconds"],
        "mapped_rtl_candidates": data["mapped_rtl_candidates"],
        "clipped_ranked_spans": data["clipped_ranked_spans"],
    }


def grouped_checks(rows, groups, ranking_mode="R9"):
    options = [f"R{i}" for i in range(13 if ranking_mode=="R12" else 12 if ranking_mode=="R11" else 11 if ranking_mode=="R10" else 10)]
    folds = []
    for name, held in groups.items():
        training = [row for row in rows if row["task"] not in held]
        test = [row for row in rows if row["task"] in held]
        if not training or not test:
            raise ValueError("invalid held-out fold")
        select = max(
            options, key=lambda m: mean(row["methods"][m]["reciprocal_rank"] for row in training)
        )
        folds.append(
            {
                "fold": name,
                "training": [r["task"] for r in training],
                "test": held,
                "diagnostic_selected": select,
                f"fixed_{ranking_mode.lower()}_mrr": mean(r["methods"][ranking_mode]["reciprocal_rank"] for r in test),
                f"fixed_{ranking_mode.lower()}_top5": mean(r["methods"][ranking_mode]["top_5"] for r in test),
                "selected_test_mrr": mean(r["methods"][select]["reciprocal_rank"] for r in test),
                "selected_test_top5": mean(r["methods"][select]["top_5"] for r in test),
            }
        )
    return folds


def evaluate(output, annotations, designs, *, policy=POLICY, schema="phase16G", evaluation_dir=None):
    ranking_mode = policy["ranking_mode"]
    packet_mode = ranking_mode + "/" + policy["evidence_mode"]
    freeze = read(output / "generation-freeze.json")
    if freeze["policy"] != policy or freeze["code_hashes"] != code_hashes():
        raise ValueError("algorithm or policy changed")
    for name, sha in freeze["sha256"].items():
        if digest(output / name) != sha:
            raise ValueError("generated artifact changed")
    # Only evaluator reads ground truth after complete generation seal validation.
    labels = read(annotations)
    groups = read(designs)
    if set(labels) != set(freeze["tasks"]) or sorted(
        t for members in groups.values() for t in members
    ) != sorted(labels):
        raise ValueError("development split changed")
    rows = []
    for name in freeze["tasks"]:
        raw = read(output / f"{name}.json")
        total = raw["total_lines"]
        methods = {k: rank_metrics(v, labels[name], total) for k, v in raw["rankings"].items()}
        packets = {k: packet_metrics(v, labels[name], total) for k, v in raw["packets"].items()}
        row = {
            k: raw[k]
            for k in (
                "task",
                "analysis_config_sha256",
                "packet_sha256",
                "hardware_config_sha256",
                "compression",
                "anomalies",
                "waveform",
                "analysis_seconds",
                "runtime_seconds",
                "peak_rss_kib",
                "analysis_breakdown",
            )
        }
        row.update(
            methods=methods,
            packets=packets,
            citation_failures=sum(p["citation_failures"] for p in packets.values()),
        )
        rows.append(row)
    rank_fields = [
        "top_1",
        "top_3",
        "top_5",
        "top_10",
        "top_20",
        "top_50",
        "reciprocal_rank",
        "relevant_rtl_recall",
        "search_space_reduction",
        "candidate_pool_size",
    ]
    packet_fields = [
        "initial_hit",
        "initial_recall",
        "hit_within_two",
        "two_query_recall",
        "redundancy",
        "useful_rtl_bytes",
        "initial_bytes",
        "total_serialized_bytes",
        "fallback_bytes",
        "runtime_seconds",
    ]
    aggregate = {
        method: {field: mean(row["methods"][method][field] for row in rows) for field in rank_fields}
        for method in rows[0]["methods"]
    }
    packet_aggregate = {
        method: {
            **{field: mean(row["packets"][method][field] for row in rows) for field in packet_fields},
            "citation_failures": sum(row["packets"][method]["citation_failures"] for row in rows),
        }
        for method in rows[0]["packets"]
    }
    r = aggregate[ranking_mode]
    e = packet_aggregate[packet_mode]
    all_checks = sum(row["citation_failures"] for row in rows)
    gate = {
        "top5": sum(row["methods"][ranking_mode]["top_5"] for row in rows) >= 4,
        "mrr": r["reciprocal_rank"] >= 0.4,
        "recall": r["relevant_rtl_recall"] >= 0.7,
        "log_compression": next(
            row["compression"]["compression_ratio"] for row in rows if row["task"] == "task02"
        )
        >= 0.95,
        "exact_citations": all_checks == 0,
    }
    extra = {
        "top1": sum(row["methods"][ranking_mode]["top_1"] for row in rows) >= 2,
        "initial_hit": sum(row["packets"][packet_mode]["initial_hit"] for row in rows) >= 4,
        "initial_recall": e["initial_recall"] >= 0.3,
        "within_two": sum(row["packets"][packet_mode]["hit_within_two"] for row in rows) >= 5,
        "redundancy": e["redundancy"] <= 0.1,
    }
    result = {
        "schema": schema,
        "candidate_policy": policy,
        "generation_freeze_sha256": digest(output / "generation-freeze.json"),
        "annotations_sha256": digest(annotations),
        "design_groups_sha256": digest(designs),
        "tasks": rows,
        "aggregate": aggregate,
        "packet_aggregate": packet_aggregate,
        "gate": gate,
        "extra": extra,
        "heldout_evaluated": 0,
        "new_model_sessions": 0,
        "loto": grouped_checks(rows, {name: [name] for name in labels}, ranking_mode),
        "lodo": grouped_checks(rows, groups, ranking_mode),
    }
    destination = evaluation_dir or output
    (destination / "summary.json").write_text(json.dumps(result, indent=2))
    (destination / "freeze.json").write_text(
        json.dumps(
            {"commit": freeze["commit"], "sha256": {p.name: digest(p) for p in destination.glob("*.json")}},
            indent=2,
        )
    )
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    g = sub.add_parser("generate")
    for arg in ("catalog", "baseline", "output", "cache"):
        g.add_argument("--" + arg, type=Path, required=True)
    g.add_argument("--jobs", type=int, default=3)
    e = sub.add_parser("evaluate")
    for arg in ("output", "annotations", "designs"):
        e.add_argument("--" + arg, type=Path, required=True)
    a = p.parse_args()
    if a.action == "evaluate":
        result = evaluate(a.output, a.annotations, a.designs)
        print(
            json.dumps(
                {
                    "aggregate": result["aggregate"],
                    "packet_aggregate": result["packet_aggregate"],
                    "gate": result["gate"],
                    "extra": result["extra"],
                },
                indent=2,
            )
        )
        return
    tasks = [t for t in read(a.catalog) if t["split"] == "development"]
    if len(tasks) != 6 or len({t["challenge_id"] for t in tasks}) != 6:
        raise ValueError("six development tasks required")
    baseline = read(a.baseline / "freeze.json")
    for file, sha in baseline["sha256"].items():
        if digest(a.baseline / file) != sha:
            raise ValueError("baseline changed")
    a.output.mkdir(mode=0o700)
    hashes = code_hashes()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    with ProcessPoolExecutor(max_workers=a.jobs, max_tasks_per_child=1) as pool:
        futures = [pool.submit(generate_task, t, a.baseline, a.output, a.cache) for t in tasks]
        names = [future.result() for future in futures]
    if hashes != code_hashes():
        raise ValueError("analysis code changed during generation")
    (a.output / "generation-freeze.json").write_text(
        json.dumps(
            {
                "commit": commit,
                "policy": POLICY,
                "code_hashes": hashes,
                "catalog_sha256": digest(a.catalog),
                "baseline_sha256": digest(a.baseline / "freeze.json"),
                "tasks": names,
                "sha256": {f"{name}.json": digest(a.output / f"{name}.json") for name in names},
            },
            indent=2,
        )
    )
    print("six development tasks frozen; no annotations read")


if __name__ == "__main__":
    main()
