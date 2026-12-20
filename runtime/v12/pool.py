"""Bounded AST-backed extension of a frozen candidate pool."""
from collections import defaultdict

import json

from pyslang import ast

from runtime.hardware.graph_store import fixed_interval
from runtime.hardware.signal_dependency import Builder, references
from runtime.localization.ranking_forensics import key
from runtime.localization.temporal_slice import overlap

CLASSES = ("port", "control", "latched", "address")


def stable(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def lines(rows):
    return {(r["path"], n) for r in rows for n in range(r["start_line"], r["end_line"] + 1)}


class RecoveryBuilder(Builder):
    """Recover exact concatenation positions and guard source spans separately."""

    def ports(self, instance):
        super().ports(instance)
        for connection in instance.portConnections:
            port, expression = connection.port, connection.expression
            direction = port.direction.name
            if direction == "Out" and isinstance(expression, ast.AssignmentExpression):
                expression = expression.left
            if direction not in {"In", "Out"} or not isinstance(expression, ast.ConcatenationExpression):
                continue
            if not port.type.hasFixedRange or port.type.bitWidth != expression.type.bitWidth:
                continue
            bounds = port.type.fixedRange
            offset = bounds.left
            step = -1 if bounds.isDescending else 1
            for operand in expression.operands:
                end = offset + step * (operand.type.bitWidth - 1)
                formal = [(port.hierarchicalPath, {"kind": "Simple", "left": str(offset), "right": str(end)})]
                actual = references(operand, destinations=direction == "Out")
                if len(actual) == 1 and isinstance(operand, (ast.NamedValueExpression, ast.ElementSelectExpression, ast.RangeSelectExpression)):
                    src, dst = (actual, formal) if direction == "In" else (formal, actual)
                    self.connect(src, dst, "PORT", operand, recovered="exact_port_concatenation")
                offset = end + step


def edge_class(edge, graph):
    kind = edge["kind"]
    if kind == "PORT":
        return "port"
    if kind in {"MEMORY"} or edge.get("reason") == "write index":
        return "address"
    if kind in {"CONTROL", "ENABLE", "RESET"}:
        return "control"
    if kind in {"DATA", "SEQUENTIAL"} and graph.nodes.get(edge["source"], {}).get("register"):
        return "latched"
    return None


def edge_index(graph):
    """Use elaborated graph edge spans and the exact guard expression spans."""
    rows = []
    for edge in graph.edges:
        family = edge_class(edge, graph)
        if family and edge.get("location") and edge["source"] in graph.nodes and edge["target"] in graph.nodes:
            if graph.nodes[edge["source"]].get("kind") != "UNKNOWN" and graph.nodes[edge["target"]].get("kind") != "UNKNOWN":
                rows.append({**edge, "family": family})
    for a in graph.constructs:
        if a["kind"] != "ASSIGNMENT":
            continue
        for guard in a.get("guards", []):
            if not guard.get("source"):
                continue
            for source, ss in guard["reads"]:
                for target, ts in a["target_accesses"]:
                    rows.append({"source": source, "target": target, "kind": "CONTROL", "family": "control",
                                 "source_select": ss, "target_select": ts, "location": guard["source"],
                                 "assignment": a["id"], "polarity": guard["polarity"], "guard": guard["expression"]})
    return sorted({stable(row): row for row in rows}.values(), key=stable)


def scope_index(graph, slices, base, compiled):
    graph_spans = [n["source"] for n in graph.nodes.values() if n.get("source")]
    graph_spans += [a["source"] for a in graph.constructs if a.get("source")]
    graph_spans += [e["location"] for e in edge_index(graph)]
    reachable = [r for s in slices for r in s["locations"]]
    return {"compiled": dict(compiled), "graph": sorted(set(map(key, graph_spans))),
            "reachable": sorted(set(map(key, reachable))), "pool": list(map(key, base)),
            "truncated_seeds": sum(s["truncated"] for s in slices), "seeds": len(slices)}


def collect(graph, slices, base, *, max_edges=6000, extra_hops=2):
    """Visit only the original reachable boundary and two supported edges beyond it."""
    index = defaultdict(list)
    for edge in edge_index(graph):
        index[edge["target"]].append((edge, False))
        if edge["family"] == "latched":
            index[edge["source"]].append((edge, True))
    known = {key(row) for row in base}
    frontier = []
    for seed, sliced in enumerate(slices[:24]):
        reached = {n["signal"] for n in sliced["nodes"]}
        for n in sliced["nodes"]:
            if n["signal"] not in index:
                continue
            # Guard spans omitted by earlier slicing and edges leaving a reached node
            # are boundaries even if the original slicer stopped before its cap.
            for edge, forward in index[n["signal"]]:
                next_name = edge["target" if forward else "source"]
                selected = edge.get("source_select" if forward else "target_select")
                if overlap(n.get("select"), selected) and (key(edge["location"]) not in known or next_name not in reached):
                    frontier.append((seed, n["signal"], n.get("select")))
                    break
    pending = sorted({stable(x): x for x in frontier}.values(), key=stable)
    seen, candidates = set(), {}
    inspected = 0
    for hop in range(1, extra_hops + 1):
        following = []
        for seed, name, selection in pending:
            for edge, forward in index[name]:
                if inspected >= max_edges:
                    return candidates, {"inspected": inspected, "truncated": True, "frontier": len(frontier)}
                token = (seed, stable(edge), forward)
                if token in seen:
                    continue
                seen.add(token)
                inspected += 1
                side, other = ("source", "target") if forward else ("target", "source")
                if not overlap(selection, edge.get(side + "_select")):
                    continue
                span = key(edge["location"])
                possible = any(sel is not None and fixed_interval(sel) is None for sel in (edge.get("source_select"), edge.get("target_select")))
                proof = {"edge": edge, "direction": "forward" if forward else "backward", "seed": seed,
                         "hops": hop, "possible": possible or edge["family"] != "port"}
                if span not in known:
                    row = candidates.setdefault(span, {"proofs": [], "families": set(), "seeds": set(), "hop": hop, "possible": True})
                    row["proofs"].append(proof)
                    row["families"].add(edge["family"])
                    row["seeds"].add(seed)
                    row["possible"] &= proof["possible"]
                following.append((seed, edge[other], edge.get(other + "_select")))
        pending = sorted({stable(x): x for x in following}.values(), key=stable)
    return candidates, {"inspected": inspected, "truncated": False, "frontier": len(frontier)}


def extend(base, candidates, *, allowed=CLASSES, ratio=120, files=None):
    """Return unchanged P0 rows followed by a deterministic, budgeted increment."""
    if len({key(row) for row in base}) != len(base):
        raise ValueError("duplicate P0 identity")
    covered = lines(base)
    count_cap = len(base) * ratio // 100
    line_cap = len(covered) * ratio // 100
    result = list(base)
    rejected = defaultdict(int)
    admitted = []
    for span, raw in sorted(candidates.items(), key=lambda item: (item[1]["hop"], item[1]["possible"], -len(item[1]["seeds"]), item[0])):
        proofs = [p for p in raw["proofs"] if p["edge"]["family"] in allowed]
        if not proofs:
            continue
        path, start, end = span
        if start < 1 or end < start or (files is not None and (path not in files or end > files[path])):
            rejected["invalid_source"] += 1
            continue
        new_lines = {(path, n) for n in range(start, end + 1)} - covered
        if len(result) >= count_cap or len(covered) + len(new_lines) > line_cap:
            rejected["budget"] += 1
            continue
        covered.update(new_lines)
        row = {"path": path, "start_line": start, "end_line": end, "rank": len(result) + 1, "score": 0.0,
               "signals": sorted({p["edge"][f] for p in proofs for f in ("source", "target")}),
               "reasons": ["AST-supported possible dependency"], "kinds": sorted({p["edge"]["kind"] for p in proofs}),
               "ranking_features": {"pool_provenance": {"families": sorted({p["edge"]["family"] for p in proofs}), "hops": raw["hop"]}}}
        result.append(row)
        admitted.append({"span": span, "proofs": proofs})
    return result, {"admitted": admitted, "rejected": dict(rejected), "original_lines": len(lines(base)),
                    "expanded_lines": len(covered), "count_cap": count_cap, "line_cap": line_cap}
