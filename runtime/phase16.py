"""Frozen six-task offline ablations and the Phase 17 numerical gate."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
from statistics import mean
import time
import subprocess

from runtime.evidence.context_budget import cost
from runtime.evidence.evidence_packet import packet, rtl_candidates
from runtime.evidence.log_compactor import compact
from runtime.hardware_debug import HardwareDebug
from runtime.localization.fault_seeds import select_seeds
from runtime.localization.suspicious_rtl import (
    CAUSAL_WEIGHTS,
    STATIC_ADAPTIVE_WEIGHTS,
    causal_rank,
    evaluate_ranking,
    rank,
)
from runtime.localization.temporal_slice import TemporalSlicer
from runtime.phase9_offline import waveform_baseline

STRUCTURAL = {"D": 1, "T": 0, "A": 0, "F": 0, "P": 0}


def read(path):
    return json.loads(Path(path).read_text())


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def rtl_spans(items):
    result = []
    for item in items:
        if item["kind"] == "RTL":
            citation = item["content"]["citation"]
            result.append(
                {
                    "path": citation["path"].removeprefix("source/"),
                    "start_line": citation["start_line"],
                    "end_line": citation["end_line"],
                }
            )
    return result


def verify_citations(debug, items):
    failures = 0
    checked = 0
    for item in items:
        if item["id"] in debug.store.references:
            checked += 1
            try:
                ref = debug.store.resolve(item["id"])
                content = item["content"]
                embedded = content.get("citation", content) if isinstance(content, dict) else {}
                if (
                    "excerpt" in embedded
                    and not embedded.get("display_truncated")
                    and embedded["excerpt"] != ref["excerpt"]
                ):
                    failures += 1
            except (ValueError, OSError, KeyError):
                failures += 1
    return checked, failures


def run_task(task, output, old_dir):
    identifier = task["challenge_id"]
    config_path = Path(task["hardware_config"])
    if digest(config_path) != task["hardware_config_sha256"]:
        raise ValueError("analysis config changed")
    cfg = read(config_path)
    public = Path(task["source_trial"]) / "packet"
    started = time.monotonic()
    debug = HardwareDebug(public, cfg)
    old = read(old_dir / f"{identifier}-ranks.json")
    records = debug.seed_records
    # Keep public log-derived seeds fixed across static/wave/temporal ablation.
    log_seeds = select_seeds(
        debug.graph,
        debug.failure,
        debug.store.events,
        debug.aliases,
        debug.legacy_seeds,
        time_fs=debug.time_fs,
    )
    static = TemporalSlicer(debug.graph)
    static_slices = [static.slice(seed["signal"], **debug.slice_limits) for seed in log_seeds]
    static_rank = rank(static_slices, weights=STRUCTURAL)
    same_timed = (
        [debug.slicer.slice(seed["signal"], seed["time_fs"], **debug.slice_limits) for seed in log_seeds]
        if debug.wave
        else static_slices
    )
    no_control = TemporalSlicer(
        debug.graph, debug.wave, debug.clocks, debug.aliases, dynamic_control=False
    )
    no_control_slices = [
        no_control.slice(seed["signal"], seed["time_fs"], **debug.slice_limits) for seed in records
    ]
    r5 = debug.ranking
    ranks = {
        "R0": old["keyword"],
        "R1": old["static_dependency"],
        "R2": old["full"],
        "R3": causal_rank(debug.slices, records, mode="R3", wave_available=bool(debug.wave)),
        "R4": causal_rank(
            debug.slices,
            records,
            mode="R4",
            wave_available=bool(debug.wave),
            recovery=debug.static_slices,
        ),
        "R5": r5,
        "AST_only": static_rank,
        "AST_waveform": waveform_baseline(
            static_rank, debug.wave, debug.clocks, debug.aliases, debug.time_fs
        ),
        "AST_temporal": rank(same_timed, weights=STRUCTURAL),
        "single_seed": causal_rank(
            debug.slices[:1],
            records[:1],
            wave_available=bool(debug.wave),
            recovery=debug.static_slices[:1],
        ),
        "multi_seed": r5,
        "dynamic_control_off": causal_rank(
            no_control_slices, records, wave_available=bool(debug.wave), recovery=debug.static_slices
        ),
        "dynamic_control_on": r5,
    }
    # Generate every evidence sweep before opening annotations.
    base = [item for item in debug.candidates if item["kind"] != "RTL"]
    budget_sweep = {}
    limit_sweep = {}
    checks = 0
    errors = 0
    for level, budget in [("L0", 2000), ("L1", 8000), ("L2", 16000)]:
        result = packet(debug.candidates, level, budget=budget)
        n, f = verify_citations(debug, result["items"])
        checks += n
        errors += f
        budget_sweep[str(budget)] = {
            "estimated_bytes": result["estimated_tokens"],
            "items": len(result["items"]),
            "rtl": rtl_spans(result["items"]),
        }
    for limit in (30, 100, 200, 500):
        candidates = base + rtl_candidates(debug.store, r5[:limit])
        result = packet(candidates, "L2")
        n, f = verify_citations(debug, result["items"])
        checks += n
        errors += f
        limit_sweep[str(limit)] = {
            "rtl": rtl_spans(result["items"]),
            "estimated_bytes": result["estimated_tokens"],
            "items": len(result["items"]),
        }
    # Equivalent public query sequence, fresh state in each case.
    debug.init_delivery_state()
    separate = [debug.query({"action": "analyze"}), debug.query({"action": "evidence", "level": "L1"})]
    separate_bytes = sum(cost(x) for x in separate)
    separate_ids = set(debug.delivered)
    debug.init_delivery_state()
    combined = debug.query({"action": "investigate"})
    equivalent = separate_ids == debug.delivered
    before = set(debug.delivered)
    repeat = debug.query({"action": "investigate"})
    repeat_ids = set(debug.delivered) - before
    state = debug.query({"action": "state"})
    packet_items = separate[0]["packet"]["items"] + separate[1]["items"]
    n, f = verify_citations(debug, packet_items)
    checks += n
    errors += f
    compaction = compact(debug.store)
    # Preserve full graph coverage by assignment/condition/declaration location.
    graph = [row["location"] for row in debug.graph.edges if row.get("location")]
    for row in debug.graph.constructs:
        if row["kind"] == "ASSIGNMENT":
            if row.get("source"):
                graph.append(row["source"])
            graph.extend(g["source"] for g in row.get("guards", []) if g.get("source"))
    graph.extend(node["source"] for node in debug.graph.nodes.values() if node.get("source"))
    total = sum(
        len((public / "source" / name).read_text(errors="replace").splitlines())
        for name in cfg["compile"]["rtl_files"]
    )
    data = {
        "task": identifier,
        "ranks": ranks,
        "graph": graph,
        "total_lines": total,
        "budget_sweep": budget_sweep,
        "limit_sweep": limit_sweep,
        "candidate_limit_ranks": {str(limit): r5[:limit] for limit in (30, 100, 200, 500)},
        "seeds": records,
        "log_seed_count": len(log_seeds),
        "waveform": bool(debug.wave),
        "extra_projection_count": debug.extra_projection_count,
        "fsm_observations": len(debug.fsm_events),
        "slice_nodes": sum(len(row["nodes"]) for row in debug.slices),
        "slice_edges": sum(len(row["edges"]) for row in debug.slices),
        "truncated_slices": sum(row["truncated"] for row in debug.slices),
        "analysis_seconds": debug.analysis_breakdown,
        "runtime_seconds": time.monotonic() - started,
        "citations_checked": checks,
        "citation_failures": errors,
        "query_replay": {
            "separate_calls": 2,
            "combined_calls": 1,
            "equivalent_evidence": equivalent,
            "separate_bytes": separate_bytes,
            "combined_bytes": cost(combined),
            "repeat_bytes": cost(repeat),
            "repeat_new_ids": len(repeat_ids),
            "state_bytes": cost(state),
        },
        "packet_initial": rtl_spans(packet_items),
        "compression": {
            "raw_bytes": (public / "failure.log").stat().st_size,
            "compact_bytes": cost(compaction),
            "compression_ratio": 1 - cost(compaction) / (public / "failure.log").stat().st_size,
        },
    }
    (output / f"{identifier}-observations.json").write_text(json.dumps(data))
    return identifier


def summarize(output, identifiers, annotations, old_summary, source_freeze):
    labels = read(annotations)
    if set(labels) != set(identifiers):
        raise ValueError("development annotations do not match split")
    rows = []
    for identifier in identifiers:
        data = read(output / f"{identifier}-observations.json")
        relevant = labels[identifier]
        total = data["total_lines"]

        def measure(ranking):
            return evaluate_ranking(ranking, relevant, total)

        row = {
            key: value
            for key, value in data.items()
            if key
            not in {
                "ranks",
                "graph",
                "candidate_limit_ranks",
                "packet_initial",
                "seeds",
                "budget_sweep",
                "limit_sweep",
            }
        }
        row["methods"] = {name: measure(ranking) for name, ranking in data["ranks"].items()}
        row["graph_recall"] = measure(data["graph"])["relevant_rtl_recall"]
        row["initial_packet_recall"] = measure(data["packet_initial"])["relevant_rtl_recall"]
        row["budget_sweep"] = {
            key: {
                **{k: v for k, v in val.items() if k != "rtl"},
                "recall": measure(val["rtl"])["relevant_rtl_recall"],
            }
            for key, val in data["budget_sweep"].items()
        }
        row["limit_sweep"] = {
            key: {
                **{k: v for k, v in val.items() if k != "rtl"},
                "packet_recall": measure(val["rtl"])["relevant_rtl_recall"],
                "ranking_recall": measure(data["candidate_limit_ranks"][key])["relevant_rtl_recall"],
            }
            for key, val in data["limit_sweep"].items()
        }
        rows.append(row)
    metrics = (
        "top_1",
        "top_3",
        "top_5",
        "reciprocal_rank",
        "relevant_rtl_recall",
        "search_space_reduction",
    )
    aggregate = {
        method: {key: mean(row["methods"][method][key] for row in rows) for key in metrics}
        for method in rows[0]["methods"]
    }
    # Verify historical R0-R2 exact results against frozen metrics.
    for old in read(old_summary):
        row = next(r for r in rows if r["task"] == old["task"])
        for name, baseline in [("R0", "keyword"), ("R1", "static_dependency"), ("R2", "full")]:
            if row["methods"][name] != old[baseline]:
                raise ValueError("frozen baseline metric mismatch")
    new = aggregate["R5"]
    errors = sum(row["citation_failures"] for row in rows)
    task02 = next(row for row in rows if row["task"] == "task02")
    # The compactor reports raw bytes and compact body bytes independently of model input.
    c = task02["compression"]
    compression = c.get("compression_ratio")
    if compression is None:
        raise ValueError(f"compression metric unavailable: {list(c)}")
    gate = {
        "top5": sum(row["methods"]["R5"]["top_5"] for row in rows) >= 4,
        "mrr": new["reciprocal_rank"] >= 0.40,
        "recall": new["relevant_rtl_recall"] >= 0.70,
        "log_compression": compression >= 0.95,
        "exact_citations": errors == 0,
    }
    result = {
        "source_freeze_sha256": digest(source_freeze),
        "annotation_sha256": digest(annotations),
        "weights": CAUSAL_WEIGHTS,
        "static_adaptive_weights": STATIC_ADAPTIVE_WEIGHTS,
        "tasks": rows,
        "aggregate": aggregate,
        "gate": gate,
        "phase17_eligible": all(gate.values()),
        "heldout_evaluated": 0,
        "new_model_sessions": 0,
    }
    (output / "summary.json").write_text(json.dumps(result, indent=2))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("catalog", "annotations", "baseline", "freeze", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--jobs", type=int, default=3)
    a = p.parse_args()
    freeze = read(a.freeze)
    for path, sha in freeze["sha256"].items():
        if digest(path) != sha:
            raise ValueError("baseline seal changed")
    tasks = [row for row in read(a.catalog) if row["split"] == "development"]
    if len(tasks) != 6 or len({t["challenge_id"] for t in tasks}) != 6:
        raise ValueError("six independent development tasks required")
    source_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    a.output.mkdir(mode=0o700)
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        futures = [pool.submit(run_task, task, a.output, a.baseline) for task in tasks]
        identifiers = [future.result() for future in futures]
    result = summarize(a.output, identifiers, a.annotations, a.baseline / "summary.json", a.freeze)
    (a.output / "freeze.json").write_text(
        json.dumps(
            {
                "commit": source_commit,
                "sha256": {path.name: digest(path) for path in a.output.glob("*.json")},
            },
            indent=2,
        )
    )
    print(json.dumps({"aggregate": result["aggregate"], "gate": result["gate"]}, indent=2))


if __name__ == "__main__":
    main()
