"""Independent aggregate coverage-loss evaluation of a sealed public index."""
import argparse
from collections import Counter
import json
from pathlib import Path

from runtime.localization.ranking_forensics import intersects
from runtime.phase16 import digest, read


def spans(keys):
    return [{"path": p, "start_line": lo, "end_line": hi} for p, lo, hi in keys]


def audit(index, labels):
    stages = [("graph", spans(index["graph"])), ("reachable", spans(index["reachable"])),
              ("pool", spans(index["pool"])), ("positive", spans(index["positive"])), ("top5", spans(index["top5"])),
              ("top200", spans(index["top200"])), ("first", spans(index["first"])), ("two", spans(index["two"]))]
    result = Counter()
    coverage = {name: sum(any(intersects(r, label) for r in rows) for label in labels) for name, rows in stages}
    compiled = index["compiled"]
    for label in labels:
        if label["path"] not in compiled or not 1 <= label["start_line"] <= label["end_line"] <= compiled[label["path"]]:
            result["compile_or_source_mapping"] += 1
            continue
        for name, rows in stages[:3]:
            if not any(intersects(row, label) for row in rows):
                result[{"graph": "dependency_graph", "reachable": "seed_or_slice_boundary", "pool": "candidate_filter"}[name]] += 1
                break
        else:
            result["present_in_pool"] += 1
    return {"first_loss": dict(result), "coverage": coverage, "denominator": len(labels),
            "truncated_seeds": index["truncated_seeds"], "seeds": index["seeds"]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--frozen", type=Path, required=True)
    p.add_argument("--annotations", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    from tools.v12.offline import verify_freeze, PROTOCOL
    seal = verify_freeze(args.frozen, "audit")
    if digest(args.annotations) != PROTOCOL["annotations_sha256"]:
        raise ValueError("annotation seal mismatch")
    labels = read(args.annotations)
    result = {"tasks": {name: audit(read(args.frozen / (name + ".json"))["audit"], labels[name]) for name in seal["tasks"]}}
    result["first_loss"] = dict(sum((Counter(row["first_loss"]) for row in result["tasks"].values()), Counter()))
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps(result["first_loss"]))


if __name__ == "__main__":
    main()
