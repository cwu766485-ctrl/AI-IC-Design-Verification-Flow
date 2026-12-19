"""Re-evaluate ranked-head evidence allocation on frozen ranking data."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
from statistics import mean

from runtime.evidence.context_budget import cost
from runtime.evidence.evidence_packet import packet
from runtime.hardware_debug import HardwareDebug
from runtime.localization.suspicious_rtl import evaluate_ranking
from runtime.phase16 import read, digest, rtl_spans, verify_citations


def replay(task, ranks_dir, destination, cache):
    name = task["challenge_id"]
    cfg = Path(task["hardware_config"])
    if digest(cfg) != task["hardware_config_sha256"]:
        raise ValueError("hardware configuration changed")
    debug = HardwareDebug(Path(task["source_trial"]) / "packet", read(cfg), cache_dir=cache)
    frozen = read(ranks_dir / f"{name}-observations.json")
    if debug.ranking != frozen["ranks"]["R5"]:
        raise ValueError("ranking changed during context-only replay")
    sweeps = {}
    checked = 0
    failures = 0
    for level, budget in [("L0", 2000), ("L1", 8000), ("L2", 16000)]:
        for promoted in (False, True):
            result = packet(debug.candidates, level, budget=budget, ranked_head=promoted)
            n, f = verify_citations(debug, result["items"])
            checked += n
            failures += f
            sweeps[f'{level}_{"reserved" if promoted else "original"}'] = {
                "bytes": result["estimated_tokens"],
                "rtl": rtl_spans(result["items"]),
                "rtl_items": sum(i["kind"] == "RTL" for i in result["items"]),
            }
    debug.init_delivery_state()
    separate = [debug.query({"action": "analyze"}), debug.query({"action": "evidence", "level": "L1"})]
    ids = debug.delivered.copy()
    separate_cost = sum(cost(reply) for reply in separate)
    debug.init_delivery_state()
    combined = debug.query({"action": "investigate"})
    initial = combined["replies"][0]["packet"]["items"] + combined["replies"][1]["items"]
    equivalent = ids == debug.delivered
    repeat = debug.query({"action": "investigate"})
    repeated = repeat["replies"][0]["packet"]["items"] + repeat["replies"][1]["items"]
    duplicate = len(ids & {item["id"] for item in repeated})
    page = debug.query(
        {"action": "expand", "method": "get_ranked_suspects", "args": {"offset": 200, "limit": 30}}
    )
    n, f = verify_citations(debug, initial + repeated + page["items"])
    checked += n
    failures += f
    raw = {
        "task": name,
        "total_lines": frozen["total_lines"],
        "sweeps": sweeps,
        "initial_rtl": rtl_spans(initial),
        "separate_calls": 2,
        "combined_calls": 1,
        "separate_bytes": separate_cost,
        "combined_bytes": cost(combined),
        "equivalent": equivalent,
        "duplicate_ids": duplicate,
        "further_page_items": len(page["items"]),
        "citation_checks": checked,
        "citation_failures": failures,
        "analysis_breakdown": debug.analysis_breakdown,
    }
    (destination / f"{name}.json").write_text(json.dumps(raw))
    return name


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("catalog", "annotations", "ranks", "output", "cache"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--jobs", type=int, default=3)
    args = p.parse_args()
    freeze = read(args.ranks / "freeze.json")
    for file, expected in freeze["sha256"].items():
        if digest(args.ranks / file) != expected:
            raise ValueError("frozen rank digest changed")
    tasks = [task for task in read(args.catalog) if task["split"] == "development"]
    if len(tasks) != 6:
        raise ValueError("six development tasks required")
    args.output.mkdir(mode=0o700)
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(replay, task, args.ranks, args.output, args.cache) for task in tasks]
        identifiers = [future.result() for future in futures]
    labels = read(args.annotations)
    rows = []
    for name in identifiers:
        row = read(args.output / f"{name}.json")

        def recall(spans):
            return evaluate_ranking(spans, labels[name], row["total_lines"])["relevant_rtl_recall"]

        row["initial_recall"] = recall(row.pop("initial_rtl"))
        for item in row["sweeps"].values():
            item["recall"] = recall(item.pop("rtl"))
        rows.append(row)
    aggregate = {
        key: {
            "recall": mean(row["sweeps"][key]["recall"] for row in rows),
            "rtl_items": sum(row["sweeps"][key]["rtl_items"] for row in rows),
        }
        for key in rows[0]["sweeps"]
    }
    result = {
        "tasks": rows,
        "aggregate": aggregate,
        "initial_recall": mean(row["initial_recall"] for row in rows),
        "citation_failures": sum(row["citation_failures"] for row in rows),
        "duplicate_ids": sum(row["duplicate_ids"] for row in rows),
        "heldout_evaluated": 0,
        "new_model_sessions": 0,
    }
    (args.output / "summary.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
