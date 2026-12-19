"""Evaluate localization and evidence budgets on the registered development set.

Only the development packet/config is used to rank. Private annotations are
read after rankings are frozen. Held-out tasks are excluded by split.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path

from runtime.hardware_debug import HardwareDebug
from runtime.localization.suspicious_rtl import evaluate_ranking, rank, WEIGHTS
from runtime.localization.temporal_slice import TemporalSlicer


def analyze_task(task, output):
    identifier = task["challenge_id"]
    config_file = Path(task["hardware_config"])
    if hashlib.sha256(config_file.read_bytes()).hexdigest() != task["hardware_config_sha256"]:
        raise ValueError("development analysis config changed")
    config = json.loads(config_file.read_text())
    packet = Path(task["source_trial"]) / "packet"
    debug = HardwareDebug(packet, config)
    ranked = debug.ranking
    structure = rank(debug.slices, weights={"D": 1, "T": 0, "A": 0, "F": 0, "P": 0})
    static_slicer = TemporalSlicer(debug.graph)
    static = rank([static_slicer.slice(seed, **debug.slice_limits)
                   for seed in debug.seeds], failure_signals=debug.seeds)
    ranks = {"full": ranked, "structure": structure, "static": static}
    (output / f"{identifier}-ranks.json").write_text(json.dumps(ranks))
    analyzed = debug.query({"action": "analyze"})
    packets = [analyzed["packet"], debug.query({"action": "evidence", "level": "L1"}),
               debug.query({"action": "evidence", "level": "L2"})]
    request = {"action": "expand", "method": "get_failure_event", "args": {"event_id": debug.failure["event_id"]}}
    delta = debug.query(request)
    if not delta["items"] or debug.query(request)["items"]:
        raise ValueError("delta evidence retrieval failed")
    files = config["compile"]["rtl_files"]
    total = sum(len((packet / "source" / name).read_text(errors="replace").splitlines()) for name in files)
    summary = {"task": identifier, "wave": debug.wave is not None,
               "wave_signals": len(debug.wave.signals) if debug.wave else 0,
               "clock_edges": {key: len(value) for key, value in debug.clocks.edges.items()} if debug.clocks else {},
               "protocol_events": dict(Counter(e["type"] for e in debug.protocol_events)),
               "failure_time_ns": debug.failure["time_ns"], "ranked": len(ranked), "seeds": debug.seeds,
               "packets": [item["estimated_tokens"] for item in packets],
               "raw_bytes": sum((packet / "source" / name).stat().st_size for name in files) +
                            (packet / "failure.log").stat().st_size,
               "total_rtl_lines": total}
    (output / f"{identifier}-evidence.json").write_text(json.dumps(packets))
    return summary


def evaluate(catalog, annotation_path, output, jobs):
    development = [row for row in catalog if row["split"] == "development"]
    if len(development) != 6 or len({row["challenge_id"] for row in development}) != 6:
        raise ValueError("expected six distinct development tasks")
    output.mkdir(mode=0o700)
    with ProcessPoolExecutor(max_workers=jobs) as executor:
        futures = [executor.submit(analyze_task, task, output) for task in development]
        rows = [future.result() for future in futures]
    # Rank generation has ended. Ground truth is evaluator-only.
    annotations = json.loads(Path(annotation_path).read_text())
    if set(annotations) != {row["task"] for row in rows}:
        raise ValueError("annotations must cover only the development split")
    for row in rows:
        ranks = json.loads((output / f"{row['task']}-ranks.json").read_text())
        for method, ranking in ranks.items():
            row[method] = evaluate_ranking(ranking, annotations[row["task"]], row["total_rtl_lines"])
        print(json.dumps(row), flush=True)
    result = {"weights": WEIGHTS, "annotation_sha256": hashlib.sha256(Path(annotation_path).read_bytes()).hexdigest(),
              "tasks": rows, "heldout_evaluated": 0}
    (output / "summary.json").write_text(json.dumps(result, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    evaluate(json.loads(args.catalog.read_text()), args.annotations, args.output, args.jobs)


if __name__ == "__main__":
    main()
