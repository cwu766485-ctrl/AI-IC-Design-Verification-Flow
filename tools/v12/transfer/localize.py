"""Opt-in V1.2 transfer study. No task IDs, labels, corpus or simulation oracle."""
from collections import defaultdict, deque
from itertools import groupby

from pyslang import syntax

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.graph_store import fixed_interval
from runtime.hardware.rtl_ast import compile_rtl
from runtime.localization.ranking_forensics import key
from runtime.v12.pool import RecoveryBuilder, lines


def recover(debug):
    """Re-elaborate with the frozen precise concatenation side index."""
    root = debug.root / "source"
    manifest = CompileManifest.from_vcs(root, **debug.config["compile"])
    driver, comp, report = compile_rtl(root, manifest)
    if report["errors"]:
        raise ValueError("invalid elaborated RTL")
    return RecoveryBuilder(driver.sourceManager, root).build(comp.getRoot())


def checker_binding(debug):
    """Bind a typed timeout to its enclosing loop, never to a nearby comment.

    Accept a single direct scalar test point on a DUT instance. A preceding
    edge event in the same block is a possible start, never an observed ID.
    """
    failure = debug.failure
    if failure.get("tag") not in {"TIMEOUT", "WAIT_EXPIRED", "DEADLINE_EXCEEDED"}:
        return None
    source, line = failure.get("source"), failure.get("line")
    paths = [p for p in debug.challenge["inputs"] if source and (p == source or p.endswith("/" + source))]
    if len(paths) != 1 or not line:
        return None
    text = debug.store.public_path(paths[0]).read_text()
    if "`" in text:  # no includes, macros or conditional elaboration in this checker subset
        return None
    tree = syntax.SyntaxTree.fromText(text)
    if len(tree.diagnostics) or tree.root.kind.name != "ModuleDeclaration":
        return None
    manager = tree.sourceManager
    top = debug.config["compile"]["top"]
    instances = [i.decl.name.valueText for m in tree.root.members if m.kind.name == "HierarchyInstantiation"
                 and m.type.valueText == top for i in m.instances if i.decl and not len(i.decl.dimensions)]
    if len(instances) != 1:
        return None

    def port(expr, direction):
        if expr.kind.name == "UnaryLogicalNotExpression":
            expr = expr.operand
        if expr.kind.name != "ScopedName" or expr.left.kind.name != "IdentifierName" or expr.right.kind.name != "IdentifierName":
            return None
        if expr.left.identifier.valueText != instances[0] or expr.separator.valueText != ".":
            return None
        name = top + "." + expr.right.identifier.valueText
        node = debug.graph.nodes.get(name, {})
        if node.get("direction") == direction and node.get("width") == 1:
            return name

    matches = []

    def visit(node):
        if not isinstance(node, syntax.SyntaxNode) or node.kind.name != "InvocationExpression":
            return
        if str(node.left).strip() not in {"$fatal", "$error"} or manager.getLineNumber(node.sourceRange.start) != line:
            return
        loop = node.parent
        while loop and loop.kind.name != "LoopStatement":
            loop = loop.parent
        if not loop or loop.repeatOrWhile.valueText != "while" or loop.parent.kind.name != "SequentialBlockStatement":
            return
        observed = port(loop.expr, "Out")
        if not observed:
            return
        items = list(loop.parent.items)
        ix = items.index(loop)
        prev = items[ix - 1] if ix else None
        request = None
        if prev and prev.kind.name == "TimingControlStatement" and prev.statement.kind.name == "EmptyStatement":
            event = prev.timingControl
            if event.kind.name == "EventControlWithExpression":
                event = event.expr
                while event.kind.name == "ParenthesizedEventExpression":
                    event = event.expr
                if event.kind.name == "SignalEventExpression" and event.edge.valueText in {"posedge", "negedge"} and not event.iffClause:
                    request = port(event.expr, "In")
        start = manager.getLineNumber((prev if request else loop).sourceRange.start)
        matches.append((observed, request, debug.store.add_span(paths[0], start, line)))

    tree.root.visit(visit)
    return matches[0] if len(matches) == 1 else None


def _edges(graph):
    """Keep elaboration order under alpha-renaming. Exclude imprecise port duplicates."""
    precise = {(e["source"], e["target"]) for e in graph.edges if e.get("recovered") == "exact_port_concatenation"}
    for index, edge in enumerate(graph.edges):
        a, b = edge["source"], edge["target"]
        if a == b or edge["kind"] not in {"CONTROL", "SEQUENTIAL", "DATA", "PORT", "MEMORY"}:
            continue
        if any(graph.nodes.get(n, {}).get("kind") not in {"PORT", "SIGNAL", "MEMORY"} for n in (a, b)):
            continue
        if edge["kind"] == "PORT":
            if (a, b) in precise and not edge.get("recovered"):
                continue
        elif a.rpartition(".")[0] != b.rpartition(".")[0]:
            continue
        if any(edge.get(k) and fixed_interval(edge[k]) is None for k in ("source_select", "target_select")):
            continue
        yield index, edge


def _overlaps(a, b):
    return a is None or b is None or max(a[0], b[0]) <= min(a[1], b[1])


def walk(graph, root, *, forward, max_edges=6000, max_nodes=1200, max_depth=20):
    """BFS keyed by elaborated signal and selection. Store a shortest edge proof."""
    a, b = ("source", "target") if forward else ("target", "source")
    index = defaultdict(list)
    for eid, edge in _edges(graph):
        index[edge[a]].append((eid, edge))
    queue = deque([(root, None, ())]) if root else deque()
    seen, paths = set(), {}
    inspected, truncated = 0, False
    while queue:
        signal, bits, path = queue.popleft()
        if (signal, bits) in seen:
            continue
        if len(seen) >= max_nodes or len(path) >= max_depth:
            truncated |= bool(index[signal])
            continue
        seen.add((signal, bits))
        for eid, edge in index[signal]:
            if inspected >= max_edges:
                return paths, {"truncated": True, "edges": inspected, "nodes": len(seen)}
            inspected += 1
            selected = fixed_interval(edge.get(a + "_select"))
            dest_bits = fixed_interval(edge.get(b + "_select"))
            if not _overlaps(selected, bits):
                continue
            dest = edge[b]
            if edge["kind"] == "PORT" and not selected and not dest_bits and graph.nodes[signal].get("width") == graph.nodes[dest].get("width"):
                dest_bits = bits
            trace = path + (eid,)
            paths.setdefault(eid, trace)
            queue.append((dest, dest_bits, trace))
    return paths, {"truncated": truncated, "edges": inspected, "nodes": len(seen)}


def priorities(graph, observed, request):
    back, reverse_stats = walk(graph, observed, forward=False)
    front, forward_stats = walk(graph, request, forward=True, max_edges=6000 - reverse_stats["edges"],
                                max_nodes=1200 - reverse_stats["nodes"])
    support = {}
    for eid, reverse in back.items():
        edge = graph.edges[eid]
        idx = edge.get("assignment")
        assignment = graph.constructs[idx] if idx is not None else {}
        span = assignment.get("source") or edge.get("location")
        if not span:
            continue
        direct = front.get(eid, ())
        timing = bool(assignment.get("sequential"))
        control = edge["kind"] == "CONTROL" or bool(assignment.get("guards"))
        # A register enable or control write can block progress. An output
        # connection alone gives no such evidence. No identifier tie-break.
        role = 0 if timing and control else 1 if timing or control else 2 if edge["kind"] != "PORT" else 3
        priority = (0 if direct else 1, role, len(reverse) + len(direct))
        spans = [span]
        if edge["kind"] == "CONTROL":
            spans.extend(g["source"] for g in assignment.get("guards", [])
                         if g.get("source") and any(n == edge["source"] for n, _ in g["reads"]))
        for loc in spans:
            k = key(loc)
            if k not in support or priority < support[k]["priority"]:
                support[k] = dict(priority=priority, backward=reverse, forward=direct,
                                  source=edge["source"], target=edge["target"], kind=edge["kind"])
    return support, {"backward": reverse_stats, "forward": forward_stats}


def localize(debug, base, graph=None):
    """Return a bounded union and stable ordering, without mutating the frozen implementation."""
    if debug.wave is not None:
        return list(base), {"status": "WAVEFORM_PRESENT", "groups": []}
    binding = checker_binding(debug)
    if not binding:
        return list(base), {"status": "UNBOUND", "groups": []}
    observed, request, citation = binding
    graph = graph or recover(debug)
    support, audit = priorities(graph, observed, request)
    if not support:
        return list(base), {"status": "NO_PATH", "groups": [], **audit}
    pool = {key(row): row for row in base}
    if len(pool) != len(base):
        raise ValueError("duplicate base spans")
    covered = lines(base)
    line_cap, count_cap = len(covered) * 6 // 5, len(base) * 6 // 5
    sizes = {p: len(debug.store.public_path("source/" + p).read_text().splitlines())
             for p in debug.config["compile"]["rtl_files"]}
    rejected = 0
    for k in sorted(support, key=lambda k: (support[k]["priority"], k)):
        if k in pool:
            continue
        path, lo, hi = k
        if not 1 <= lo <= hi <= sizes.get(path, 0):
            raise ValueError("AST location outside compiled public RTL")
        extra = {(path, n) for n in range(lo, hi + 1)} - covered
        if len(pool) == count_cap or len(covered) + len(extra) > line_cap:
            rejected += 1
            continue
        proof = support[k]
        pool[k] = dict(path=path, start_line=lo, end_line=hi, score=0.0, kinds=[proof["kind"]],
                       signals=[proof["source"], proof["target"]], reasons=["checker-directed AST path"])
        covered.update(extra)

    order = sorted((k for k in pool if k in support), key=lambda k: support[k]["priority"])
    groups, result = [], []
    for priority, members in groupby(order, key=lambda k: support[k]["priority"]):
        keys = list(members)
        bounds = [len(result) + 1, len(result) + len(keys)]
        for k in keys:
            groups.append(dict(span=k, bounds=bounds, **support[k]))
            trace = {"basis": "STATIC_HYPOTHESIS", "event_id": debug.failure["event_id"],
                     "evidence_id": citation, "signal": observed, "uncertain": True}
            features = dict(pool[k].get("ranking_features", {}))
            features["traces"] = {**features.get("traces", {}), "static": trace}
            result.append({**pool[k], "rank": len(result) + 1, "ranking_features": features})
    for k, row in pool.items():
        if k not in support:
            result.append({**row, "rank": len(result) + 1})
    return result, {**audit, "status": "STATIC_HYPOTHESIS", "groups": groups, "rejected": rejected,
                    "observed": observed, "request": request, "evidence_id": citation}
