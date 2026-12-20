"""Public-only Phase 20 diagnostic controls on the already frozen method."""
import argparse
from collections import defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import json
import time
import resource

from runtime.hardware_debug import HardwareDebug
from runtime.hardware.graph_store import fixed_interval
from runtime.localization.ranking_forensics import key
from runtime.localization.temporal_slice import overlap
from runtime.phase16 import read, digest
from runtime.v12.pool import lines, stable
from tools.v12.offline import PROTOCOL, input_context, verify_freeze, write


def public_index(debug, base, files):
    incoming = defaultdict(list)
    fanout = defaultdict(set)
    provenance = defaultdict(list)
    graph = debug.graph
    for edge in graph.edges:
        incoming[edge["target"]].append(edge)
        if edge["source"] != edge["target"]:
            fanout[edge["source"]].add(edge["target"])
        if edge.get("location"):
            provenance[key(edge["location"])].append({"role": edge["kind"], "source": edge["source"], "target": edge["target"],
                "source_select": edge.get("source_select"), "target_select": edge.get("target_select"), "clocks": edge.get("clocks", []),
                "polarity": edge.get("polarity"), "assignment": edge.get("assignment")})
    for a in graph.constructs:
        if a["kind"] == "ASSIGNMENT":
            for guard in a.get("guards", []):
                if guard.get("source"):
                    provenance[key(guard["source"])].append({"role": "guard", "targets": a["targets"], "reads": guard["reads"],
                         "clocks": a["clocks"], "polarity": guard["polarity"], "assignment": a["id"]})
            if a.get("source"):
                provenance[key(a["source"])].append({"role": "assignment", "targets": a["targets"], "reads": a["reads"],
                    "clocks": a["clocks"], "target_accesses": a["target_accesses"], "assignment": a["id"]})
    for name, node in graph.nodes.items():
        if node.get("source"):
            provenance[key(node["source"])].append({"role": "declaration", "signal": name, "kind": node["kind"]})
    reached = set()
    nodes = set()
    queue = deque((n["signal"], n.get("select")) for sliced in debug.slices for n in sliced["nodes"] if n["depth"] == 0)
    while queue:
        name, select = queue.popleft()
        token = (name, stable(select))
        if token in nodes:
            continue
        nodes.add(token)
        node = graph.nodes.get(name, {})
        if node.get("source"):
            reached.add(key(node["source"]))
        for edge in incoming[name]:
            if not overlap(select, edge.get("target_select")):
                continue
            if edge.get("location"):
                reached.add(key(edge["location"]))
            assignment = edge.get("assignment")
            if assignment is not None:
                for guard in graph.constructs[assignment].get("guards", []):
                    if guard.get("source"):
                        reached.add(key(guard["source"]))
            queue.append((edge["source"], edge.get("source_select")))
    side_table = [{"span": span, "instances": provenance.get(span, []), "original_seed_signals": row.get("signals", []),
                   "seed_indices": row.get("seed_indices", []), "kinds": row.get("kinds", [])} for row in base for span in [key(row)]]
    # Same-number fanout comparator over exact indexed AST spans, with the same
    # unique-line budget. No annotations or known defect locations are accepted.
    occupied = set(map(key, base))
    candidates = []
    for span, entries in provenance.items():
        path, lo, hi = span
        if span in occupied or path not in files or not 1 <= lo <= hi <= files[path]:
            continue
        names = {name for item in entries for name in [item.get("source"), item.get("target"), item.get("signal"), *item.get("targets", [])] if name}
        candidates.append((max((len(fanout[n]) for n in names), default=0), span))
    return side_table, sorted(reached), sorted(candidates, key=lambda x: (-x[0], x[1]))


def worker(task, args):
    started = time.monotonic()
    name, root, cfg, old = input_context(task, args.baseline)
    debug = HardwareDebug(root, {**cfg, "ranking_mode": "R5"}, cache_dir=args.cache)
    frozen = read(args.generated / (name + ".json"))
    public = read(args.audit / (name + ".json"))
    base = frozen["base"]
    files = public["audit"]["compiled"]
    side, reachable, ranked = public_index(debug, base, files)
    wanted = len(frozen["pool"]) - len(base)
    covered = lines(base)
    selected = []
    for _, span in ranked:
        if len(selected) == wanted:
            break
        path, lo, hi = span
        new = {(path, line) for line in range(lo, hi+1)} - covered
        if len(covered) + len(new) <= frozen["delta"]["line_cap"]:
            covered.update(new)
            selected.append(span)
    write(args.output / (name + ".json"), {"p0_side_table": side, "reachable_without_slice_caps": reachable,
          "fanout_control": selected, "same_count": len(selected) == wanted, "fanout_lines": len(covered),
          "elapsed": time.monotonic() - started, "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
    print("diagnosed", name, flush=True)
    return name


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("catalog", "baseline", "audit", "generated", "cache", "output"):
        p.add_argument("--" + arg, required=True, type=Path)
    p.add_argument("--jobs", type=int, default=2)
    args = p.parse_args()
    if digest(args.catalog) != PROTOCOL["catalog_sha256"] or digest(args.baseline / "generation-freeze.json") != PROTOCOL["baseline_freeze_sha256"]:
        raise ValueError("public inputs changed")
    verify_freeze(args.audit, "audit")
    seal = verify_freeze(args.generated, "generate")
    tasks = [t for t in read(args.catalog) if t["split"] == "development"]
    if sorted(t["challenge_id"] for t in tasks) != sorted(seal["tasks"]):
        raise ValueError("development scope changed")
    args.output.mkdir(mode=0o700)
    with ProcessPoolExecutor(max_workers=args.jobs, max_tasks_per_child=1) as executor:
        names = sorted(f.result() for f in [executor.submit(worker, t, args) for t in tasks])
    write(args.output / "freeze.json", {"tasks": names, "audit_sha256": digest(args.audit / "freeze.json"),
          "generation_sha256": digest(args.generated / "freeze.json"), "sha256": {n + ".json": digest(args.output / (n + ".json")) for n in names}})


if __name__ == "__main__":
    main()
