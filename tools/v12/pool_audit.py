"""Independent aggregate coverage-loss evaluation of a sealed public index."""
import argparse
from collections import Counter
import json
from pathlib import Path

from runtime.localization.ranking_forensics import intersects
from runtime.phase16 import digest, read


def spans(keys):
    return [{"path": p, "start_line": lo, "end_line": hi} for p, lo, hi in keys]


def audit(index, labels, supplemental=None):
    stages = [("graph", spans(index["graph"])), ("reachable", spans(index["reachable"])),
              ("pool", spans(index["pool"])), ("positive", spans(index["positive"])), ("top5", spans(index["top5"])),
              ("top200", spans(index["top200"])), ("first", spans(index["first"])), ("two", spans(index["two"]))]
    if supplemental is not None:
        stages.insert(1, ("uncapped_reachable", spans(supplemental["reachable_without_slice_caps"])))
    result = Counter()
    coverage = {name: sum(any(intersects(r, label) for r in rows) for label in labels) for name, rows in stages}
    compiled = index["compiled"]
    for label in labels:
        if label["path"] not in compiled or not 1 <= label["start_line"] <= label["end_line"] <= compiled[label["path"]]:
            result["compile_or_source_mapping"] += 1
            continue
        for name, rows in stages[:4 if supplemental is not None else 3]:
            if not any(intersects(row, label) for row in rows):
                result[{"graph": "dependency_graph", "uncapped_reachable": "seed_unreachable",
                        "reachable": "slice_or_dynamic_filter" if supplemental is not None else "seed_or_slice_boundary",
                        "pool": "candidate_filter"}[name]] += 1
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
    p.add_argument("--supplemental", type=Path)
    args = p.parse_args()
    from tools.v12.offline import verify_freeze, PROTOCOL
    seal = verify_freeze(args.frozen, "audit")
    if digest(args.annotations) != PROTOCOL["annotations_sha256"]:
        raise ValueError("annotation seal mismatch")
    labels = read(args.annotations)
    supplemental = {}
    if args.supplemental is not None:
        extra = read(args.supplemental / "freeze.json")
        if extra["audit_sha256"] != digest(args.frozen / "freeze.json") or extra["tasks"] != seal["tasks"]:
            raise ValueError("supplemental scope changed")
        for name in seal["tasks"]:
            path = args.supplemental / (name + ".json")
            if digest(path) != extra["sha256"][path.name]:
                raise ValueError("supplemental seal mismatch")
            supplemental[name] = read(path)
    result = {"tasks": {name: audit(read(args.frozen / (name + ".json"))["audit"], labels[name], supplemental.get(name)) for name in seal["tasks"]}}
    for name, row in supplemental.items():
        result["tasks"][name].update(same_count_fanout=row["same_count"], fanout_total_lines=row["fanout_lines"],
            fanout_increment=len(row["fanout_control"]), indexed_p0=len(row["p0_side_table"]),
            p0_with_instance_provenance=sum(bool(item["instances"]) for item in row["p0_side_table"]))
    result["first_loss"] = dict(sum((Counter(row["first_loss"]) for row in result["tasks"].values()), Counter()))
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps(result["first_loss"]))


if __name__ == "__main__":
    main()
