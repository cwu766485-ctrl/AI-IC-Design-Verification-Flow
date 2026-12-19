"""Replay frozen candidate evidence delivery; check all-item deduplication.

Run from the repository root with PYTHONPATH pointing to the repository.
This audit does not read evaluation annotations or invoke a model.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

from runtime.evidence.context_budget import cost, item_id
from runtime.evidence.evidence_packet import rtl_candidates
from runtime.hardware_debug import HardwareDebug
from runtime.localization.advanced_ranking import POLICY
from runtime.phase16 import digest, read
from runtime.phase16f import items_from


def replay(task, frozen_dir, cache):
    name = task["challenge_id"]
    config = Path(task["hardware_config"])
    if digest(config) != task["hardware_config_sha256"]:
        raise ValueError("hardware config changed")
    debug = HardwareDebug(
        Path(task["source_trial"]) / "packet", {**read(config), **POLICY}, cache_dir=cache
    )
    frozen = read(frozen_dir / f"{name}.json")
    if debug.ranking != frozen["rankings"]["R9"]:
        raise ValueError("rankings differ from frozen R9")
    shared = [i for i in debug.candidates if i["kind"] != "RTL"]
    results = {}
    for mode in ("E0", "E1", "E2", "E3", "E4"):
        debug.config = {**debug.config, "evidence_mode": mode}
        debug.candidates = shared + rtl_candidates(debug.store, debug.ranking[:200])
        debug.init_delivery_state()
        replies = [
            debug.query({"action": "investigate", "budget": 12000}),
            debug.query({"action": "evidence", "level": "L2"}),
        ]
        if [cost(r) for r in replies] != [
            q["bytes"] for q in frozen["packets"][f"R9/{mode}"]["queries"][:2]
        ]:
            raise ValueError("query replay differs from frozen response size")
        ids = set()
        contents = set()
        duplicate_bytes = 0
        serialized_bytes = 0
        duplicates = 0
        for item in [item for reply in replies for item in items_from(reply)]:
            size = cost(item)
            serialized_bytes += size
            content_id = item_id(item["kind"], item["content"])
            if item["id"] in ids or content_id in contents:
                duplicate_bytes += size
                duplicates += 1
            ids.add(item["id"])
            contents.add(content_id)
        results[mode] = {
            "duplicate_items": duplicates,
            "duplicate_bytes": duplicate_bytes,
            "item_bytes": serialized_bytes,
            "redundancy": duplicate_bytes / max(1, serialized_bytes),
        }
    return {"task": name, "modes": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("catalog", "frozen", "cache", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    freeze = read(args.frozen / "generation-freeze.json")
    for file, expected in freeze["sha256"].items():
        if digest(args.frozen / file) != expected:
            raise ValueError("frozen ranking digest changed")
    if digest(args.catalog) != freeze["catalog_sha256"]:
        raise ValueError("catalog changed")
    tasks = [task for task in read(args.catalog) if task["split"] == "development"]
    with ProcessPoolExecutor(max_workers=args.jobs, max_tasks_per_child=1) as pool:
        futures = [pool.submit(replay, task, args.frozen, args.cache) for task in tasks]
        rows = [future.result() for future in futures]
    result = {
        "tasks": rows,
        "frozen_sha256": digest(args.frozen / "generation-freeze.json"),
        "new_model_sessions": 0,
    }
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2)
    print(
        json.dumps(
            {
                mode: sum(row["modes"][mode]["duplicate_items"] for row in rows)
                for mode in rows[0]["modes"]
            }
        )
    )


if __name__ == "__main__":
    main()
