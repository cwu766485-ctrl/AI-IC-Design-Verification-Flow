"""Audit frozen Phase 16 R5 evidence before implementing a new ranker."""

import argparse
import json
from pathlib import Path
from runtime.phase16 import read, digest
from runtime.hardware.graph_cache import load_or_build
from runtime.localization.ranking_forensics import summarize, signal_statistics, span_groups, key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("catalog", "annotations", "baseline", "context", "cache", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    tasks = [t for t in read(args.catalog) if t["split"] == "development"]
    if len(tasks) != 6:
        raise ValueError("six development tasks required")
    for directory in (args.baseline, args.context):
        freeze = read(directory / "freeze.json")
        for file, expected in freeze["sha256"].items():
            if digest(directory / file) != expected:
                raise ValueError("historical seal changed")
    args.output.mkdir(mode=0o700)
    for task in tasks:
        name = task["challenge_id"]
        cfg = Path(task["hardware_config"])
        packet = Path(task["source_trial"]) / "packet"
        if digest(cfg) != task["hardware_config_sha256"]:
            raise ValueError("config changed")
        challenge = read(packet / "challenge.json")
        for path, sha in challenge["inputs"].items():
            if digest(packet / path) != sha:
                raise ValueError("public seal changed")
        graph, _, _ = load_or_build(packet / "source", read(cfg)["compile"], args.cache)
        frozen = read(args.baseline / f"{name}-observations.json")
        rows = frozen["ranks"]["R5"]
        data = {
            "stats": signal_statistics(graph, rows),
            "groups": [[list(k), v] for k, v in span_groups(graph, rows).items()],
        }
        (args.output / f"{name}-metadata.json").write_text(json.dumps(data))
    manifest = {p.name: digest(p) for p in args.output.glob("*.json")}
    (args.output / "freeze.json").write_text(
        json.dumps(
            {"baseline": digest(args.baseline / "freeze.json"), "metadata_sha256": manifest}, indent=2
        )
    )
    labels = read(args.annotations)
    results = []
    for task in tasks:
        name = task["challenge_id"]
        frozen = read(args.baseline / f"{name}-observations.json")
        data = read(args.output / f"{name}-metadata.json")
        row = summarize(
            frozen["ranks"]["R5"],
            labels[name],
            data["stats"],
            {tuple(k): v for k, v in data["groups"]},
            frozen["waveform"],
            read(args.context / f"{name}.json")["initial_rtl"],
            frozen["ranks"]["single_seed"],
        )
        results.append({"task": name, **row})
    (args.output / "summary.json").write_text(json.dumps(results, indent=2))
    print(
        json.dumps(
            [
                {
                    "task": r["task"],
                    "count": r["candidate_count"],
                    "first": r["first"]["rank"] if r["first"] else None,
                    "gap": r["score_gap"],
                    "ties": r["tie_fraction"],
                }
                for r in results
            ]
        )
    )


if __name__ == "__main__":
    main()
