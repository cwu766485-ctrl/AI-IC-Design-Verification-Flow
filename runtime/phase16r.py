"""Phase 16R. Generate sealed development rankings or evaluate a complete seal."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import resource
import subprocess
import time

from runtime.evidence.context_budget import cost
from runtime.evidence.evidence_packet import rtl_candidates
from runtime.evidence.log_compactor import compact
from runtime.hardware_debug import HardwareDebug
from runtime.localization.obligation_trace import MODES, POLICY
from runtime.localization.ranking_forensics import key, intersects
from runtime.phase16 import read, digest
from runtime.phase16f import canonical_sha, code_hashes, evaluate, rank_metrics
from runtime.phase16q import query_run

BASELINE_SHA = "4df5d6931ff38a425994581eda59502a2bbfefaa229cc1439919aaff04eb5c21"
FORMAL = POLICY["ranking_mode"] + "/" + POLICY["evidence_mode"]


def generate_task(task, baseline, output, cache):
    started = time.monotonic()
    name = task["challenge_id"]
    config = Path(task["hardware_config"])
    root = Path(task["source_trial"]) / "packet"
    if (
        digest(config) != task["hardware_config_sha256"]
        or digest(root / "challenge.json") != task["packet_sha256"]
    ):
        raise ValueError("public seal mismatch")
    cfg = {**read(config), **POLICY}
    debug = HardwareDebug(root, cfg, cache_dir=cache)
    analysis = time.monotonic() - started
    old = read(baseline / f"{name}.json")
    for field in ("packet_sha256", "hardware_config_sha256"):
        if old[field] != task[field]:
            raise ValueError("baseline inputs changed")
    suite = old["rankings"]
    for method in ("R5", "single_temporal", "R11"):
        if debug.ranking_suite[method] != suite[method]:
            raise ValueError("frozen ranking differs: " + method)
    suite.update({m: debug.ranking_suite[m] for m in sorted(MODES)})
    pool = {key(r) for r in suite["R5"]}
    if any(len(rows) != len(pool) or {key(r) for r in rows} != pool for rows in suite.values()):
        raise ValueError("candidate set changed")
    total = sum(
        len((root / "source" / path).read_text(errors="replace").splitlines())
        for path in cfg["compile"]["rtl_files"]
    )
    if total != old["total_lines"]:
        raise ValueError("line denominator differs")
    shared = [i for i in debug.candidates if i["kind"] != "RTL"]
    packets = {}
    comparisons = [(m, "E5") for m in ["single_temporal", "R11", *sorted(MODES)]]
    comparisons += [("R12", s) for s in ("E0", "E1", "E2", "E3", "E4", "E4-trace")]
    comparisons.append(("R11", "E1"))
    for m, s in comparisons:
        debug.ranking_mode = m
        debug.ranking = suite[m]
        debug.config = {**cfg, "ranking_mode": m, "evidence_mode": s}
        debug.candidates = shared + rtl_candidates(debug.store, debug.ranking[:200])
        debug.init_delivery_state()
        packets[m + "/" + s] = query_run(debug)
    # Reconstruct a clean runtime, including the evidence store and counters.
    fresh = HardwareDebug(root, cfg, cache_dir=cache)
    packets["independent/" + FORMAL] = query_run(fresh)
    if (
        fresh.ranking != suite["R12"]
        or packets[FORMAL]["queries"] != packets["independent/" + FORMAL]["queries"]
    ):
        raise ValueError("runtime replay changed")
    if packets["R11/E1"]["queries"] != old["packets"]["R11/E1"]["queries"]:
        raise ValueError("historical R11/E1 response or state changed")
    data = {
        "task": name,
        "policy": POLICY,
        "analysis_config_sha256": canonical_sha(cfg),
        "hardware_config_sha256": digest(config),
        "packet_sha256": digest(root / "challenge.json"),
        "input_hashes": debug.challenge["inputs"],
        "total_lines": total,
        "rankings": suite,
        "packets": packets,
        "compression": {
            "compression_ratio": 1 - cost(compact(debug.store)) / (root / "failure.log").stat().st_size
        },
        "anomalies": debug.anomalies,
        "waveform": bool(debug.wave),
        "analysis_seconds": analysis,
        "runtime_seconds": time.monotonic() - started,
        "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "analysis_breakdown": debug.analysis_breakdown,
        "obligations": debug.obligation_audit,
    }
    with (output / f"{name}.json").open("x") as stream:
        json.dump(data, stream, separators=(",", ":"))
    return name


def verify_scope(seal):
    tasks = seal["tasks"]
    if len(tasks) != 6 or len(set(tasks)) != 6 or any(Path(t).name != t for t in tasks):
        raise ValueError("six distinct development tasks required")
    if set(seal["sha256"]) != {f"{t}.json" for t in tasks}:
        raise ValueError("incomplete development ranking seal")


def generate(args):
    tasks = [t for t in read(args.catalog) if t["split"] == "development"]
    path = args.baseline / "generation-freeze.json"
    if digest(path) != BASELINE_SHA:
        raise ValueError("expected the registered phase16Q baseline")
    seal = read(path)
    verify_scope(seal)
    if (
        sorted(t["challenge_id"] for t in tasks) != sorted(seal["tasks"])
        or digest(args.catalog) != seal["catalog_sha256"]
    ):
        raise ValueError("development catalog changed")
    for name, sha in seal["sha256"].items():
        if digest(args.baseline / name) != sha:
            raise ValueError("baseline ranking changed")
    args.output.mkdir(mode=0o700)
    hashes = code_hashes()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain", "--", "runtime"]):
        raise ValueError("commit runtime sources before generation")
    with ProcessPoolExecutor(max_workers=args.jobs, max_tasks_per_child=1) as pool:
        jobs = [pool.submit(generate_task, t, args.baseline, args.output, args.cache) for t in tasks]
        names = sorted(job.result() for job in jobs)
    if hashes != code_hashes():
        raise ValueError("runtime code changed during generation")
    freeze = {
        "commit": commit,
        "policy": POLICY,
        "code_hashes": hashes,
        "catalog_sha256": digest(args.catalog),
        "baseline_freeze_sha256": BASELINE_SHA,
        "tasks": names,
        "sha256": {f"{name}.json": digest(args.output / f"{name}.json") for name in names},
    }
    verify_scope(freeze)
    (args.output / "generation-freeze.json").write_text(json.dumps(freeze, indent=2))
    print("All development rankings and exact packets frozen without annotations.")


def evaluate_r(output, annotations, designs, destination):
    seal = read(output / "generation-freeze.json")
    verify_scope(seal)
    if seal.get("baseline_freeze_sha256") != BASELINE_SHA:
        raise ValueError("unregistered baseline")
    destination.mkdir(mode=0o700)
    # The common evaluator validates the policy, code and every task hash
    # before opening the development annotation file.
    summary = evaluate(
        output, annotations, designs, policy=POLICY, schema="phase16R", evaluation_dir=destination
    )
    labels = read(annotations)
    optimistic = []
    for row in summary["tasks"]:
        name = row["task"]
        raw = read(output / f"{name}.json")
        audit = raw["obligations"]
        eligible = {key(e): e for e in audit["events"]}
        hits = {span for span, e in eligible.items() if any(intersects(e, r) for r in labels[name])}
        optimistic.append(1 if hits else row["methods"]["R11"]["first_rank"])
        row["evidence_audit"] = {
            k: v for k, v in audit.items() if k not in ("events", "original_events", "selected")
        }
        row["evidence_audit"].update(
            eligible=len(eligible),
            relevant=len(hits),
            selected=len(audit["selected"]),
            selected_relevant=len(hits.intersection(map(tuple, audit["selected"]))),
            original_events=len(audit["original_events"]),
        )
        row["runtime_seconds"] = raw["runtime_seconds"]
        for m in ("R11", "R12"):
            metrics = row["methods"][m]
            for k in (5, 20, 200):
                metrics[f"recall_at_{k}"] = rank_metrics(
                    raw["rankings"][m][:k], labels[name], raw["total_lines"]
                )["relevant_rtl_recall"]
    summary.update(
        generation_dir=str(output.resolve()),
        status="WAITING_BUDGET_APPROVAL" if all(summary["gate"].values()) else "BLOCKED_OFFLINE_GATE",
        promotion_ceiling={
            "ranks": optimistic,
            "top5": sum(r is not None and r <= 5 for r in optimistic),
            "mrr": sum(1 / r for r in optimistic if r) / 6,
        },
    )
    (destination / "summary.json").write_text(json.dumps(summary, indent=2))
    (destination / "freeze.json").write_text(
        json.dumps(
            {"commit": seal["commit"], "sha256": {"summary.json": digest(destination / "summary.json")}},
            indent=2,
        )
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    gen = sub.add_parser("generate")
    for name in ("catalog", "baseline", "output", "cache"):
        gen.add_argument("--" + name, type=Path, required=True)
    gen.add_argument("--jobs", type=int, default=2)
    ev = sub.add_parser("evaluate")
    for name in ("output", "annotations", "designs", "evaluation"):
        ev.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.action == "generate":
        generate(args)
    else:
        summary = evaluate_r(args.output, args.annotations, args.designs, args.evaluation)
        print(json.dumps({k: summary[k] for k in ("status", "gate", "extra", "promotion_ceiling")}))


if __name__ == "__main__":
    main()
