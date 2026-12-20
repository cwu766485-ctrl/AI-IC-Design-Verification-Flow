"""Static wait-condition retrieval, with explicit absence of execution evidence."""
from collections import defaultdict, deque
import re

from runtime.evidence.checker_trace import checker_trace
from runtime.evidence.transaction_trace import identity, masked_checker_anchors, static_mask, stage
from runtime.hardware.graph_store import fixed_interval
from runtime.localization.ranking_forensics import key
from runtime.v12.pool import stable

TIMEOUT = re.compile(r"timeout|timed?\s*out|did not finish|deadlock", re.I)
CONTROL = {"CONTROL", "ENABLE", "RESET"}
WALK = CONTROL | {"DATA", "SEQUENTIAL", "PORT"}


def lifecycle(events, failure):
    """Keep all matching public requests, and retire only uniquely identified epochs."""
    target = identity(failure["message"])
    live, ambiguous = [], False
    for event in sorted(events, key=lambda e: e["start_line"]):
        if event["start_line"] >= failure["start_line"]:
            break
        fields, kind = identity(event["message"]), stage(event)
        if kind == "RESET":
            if fields:
                live = [row for row in live if not all(row["identity"].get(k) == v for k, v in fields.items())]
            else:
                ambiguous = True
        elif kind == "LAUNCH" and all(fields.get(k) == v for k, v in target.items()):
            live.append({"identity": fields, "event_id": event["event_id"], "progress": []})
        elif kind in {"CANCEL", "COMPLETION", "PROGRESS"} and "id" in fields:
            matched = [row for row in live if all(row["identity"].get(k) == v for k, v in fields.items())]
            if len(matched) == 1:
                if kind == "PROGRESS":
                    matched[0]["progress"].append(event["event_id"])
                else:
                    live.remove(matched[0])
            elif len(matched) > 1:
                ambiguous = True
    status = "BOUND_ID" if "id" in target and len(live) == 1 and not ambiguous else "AMBIGUOUS" if live else "UNBOUND"
    return {"identity": target, "status": status, "possible_requests": live}


def anchors(debug):
    check = checker_trace(debug)
    if not check.get("guard_expressions"):
        return [], [], check
    tx = {"identity": identity(debug.failure["message"])}
    # The failed operation comes directly from the failure report. The public
    # mask function may bind its interface, even when its request ID is absent.
    bound = masked_checker_anchors(debug, check, tx)
    for anchor in check.get("anchors", []):
        leaf = anchor["signal"].rsplit(".", 1)[-1]
        for expression in check["guard_expressions"]:
            if not re.search(r"\b" + re.escape(leaf) + r"\b", expression):
                continue
            if "&" in expression:
                mask = static_mask(debug, expression, tx)
                if mask:
                    bound.append({**anchor, "wrong_bits": mask[0], "mask_evidence_id": mask[1]})
            else:
                bound.append(anchor)
    # Public request-side handshake inputs, resolved only by exact name in the
    # sealed checker context or named-port bindings, provide possible starts.
    starts = []
    if bound and check.get("evidence_id"):
        excerpt = debug.store.resolve(check["evidence_id"])["excerpt"]
        tokens = set(re.findall(r"\b\w+\b", excerpt))
        for name, node in debug.graph.nodes.items():
            leaf = name.rsplit(".", 1)[-1]
            if node.get("direction") == "In" and name.count(".") == 1 and leaf in tokens and re.search(r"(?:^|_)(?:accept|start|launch|valid|req|request|ready)(?:_|$)", leaf):
                starts.append({"signal": name, "evidence_id": check["evidence_id"]})
    return bound, starts, check


def selection_bits(anchor, graph):
    name = anchor["signal"]
    if name not in graph.nodes:
        return []
    width = graph.nodes[name].get("width") or 0
    mask = anchor.get("wrong_bits")
    if mask is None:
        return [(name, None)]
    return [(name, (i, i)) for i in range(width) if mask & (1 << i)]


def walk(graph, roots, *, forward=False, max_depth=20, max_edges=6000, max_nodes=1200):
    """Directed possible paths through legal selections and explicit port crossings."""
    index = defaultdict(list)
    a, b = ("source", "target") if forward else ("target", "source")
    for edge in graph.edges:
        if edge["kind"] not in WALK or edge["source"] == edge["target"]:
            continue
        if edge["kind"] != "PORT" and edge["source"].rsplit(".", 1)[0] != edge["target"].rsplit(".", 1)[0]:
            continue
        index[edge[a]].append(edge)
    for edges in index.values():
        edges.sort(key=stable)
    points = {}
    inspected = 0
    truncated = False
    for root_index, root in enumerate(roots):
        queue = deque([(root[0], root[1], 0, ())])
        visited = set()
        while queue:
            name, interval, distance, path = queue.popleft()
            if (name, interval) in visited:
                continue
            if len(visited) >= max_nodes or inspected >= max_edges or distance >= max_depth:
                truncated = True
                continue
            visited.add((name, interval))
            for edge in index[name]:
                if inspected >= max_edges:
                    truncated = True
                    break
                inspected += 1
                selected = fixed_interval(edge.get(a + "_select"))
                if interval and selected and (interval[0] > selected[1] or selected[0] > interval[1]):
                    continue
                if edge.get(a + "_select") and selected is None:
                    continue  # no definite bit-local path through a dynamic index
                dest = edge[b]
                if graph.nodes.get(dest, {}).get("kind") in {"UNKNOWN", "CONSTANT", "PARAMETER"}:
                    continue
                other = fixed_interval(edge.get(b + "_select"))
                if edge.get(b + "_select") and other is None:
                    continue
                # Preserve a bit across explicitly equal-width, unselected ports.
                if edge["kind"] == "PORT" and selected is None and other is None and graph.nodes.get(name, {}).get("width") == graph.nodes.get(dest, {}).get("width"):
                    other = interval
                trace = (*path, edge)
                spans = [(edge.get("location"), edge["kind"] in CONTROL)]
                assignment_id = edge.get("assignment")
                if assignment_id is not None and edge["kind"] in CONTROL:
                    assignment = graph.constructs[assignment_id]
                    spans += [(g.get("source"), True) for g in assignment.get("guards", []) if any(r[0] == edge["source"] for r in g["reads"])]
                for span, control in spans:
                    if not span:
                        continue
                    entry = points.setdefault(key(span), {"distance": distance + 1, "roots": set(), "control": False, "path": trace})
                    if distance + 1 < entry["distance"]:
                        entry.update(distance=distance + 1, path=trace)
                    entry["roots"].add(root_index)
                    entry["control"] |= control
                queue.append((dest, other, distance + 1, trace))
    return points, {"inspected": inspected, "truncated": truncated}


def rerank(base, backward, forward, *, mode, event_id=None, evidence_id=None):
    """Rank only supported controls; deterministic equal-score group boundaries."""
    if mode not in {"off", "backward", "bidirectional"}:
        raise ValueError("unknown static mode")
    if mode == "off" or not backward:
        return list(base), {}
    groups = defaultdict(list)
    unsupported = []
    for row in base:
        span = key(row)
        back, front = backward.get(span), forward.get(span)
        if back and back["control"]:
            double = mode == "bidirectional" and front is not None
            distance = back["distance"] + (front["distance"] if double else 0)
            support = len(back["roots"]) + (len(front["roots"]) if double else 0)
            groups[(0 if double else 1, distance, -support)].append(row)
        else:
            unsupported.append(row)
    if not groups:
        return list(base), {}
    result, boundaries = [], {}
    for priority, rows in sorted(groups.items()):
        start, end = len(result) + 1, len(result) + len(rows)
        for original in rows:
            span = key(original)
            boundaries[span] = [start, end]
            features = dict(original.get("ranking_features", {}))
            features["static_priority"] = list(priority)
            features["traces"] = {**features.get("traces", {}), "static": {"basis": "STATIC_HYPOTHESIS", "event_id": event_id, "evidence_id": evidence_id, "uncertain": True}}
            result.append({**original, "rank": len(result) + 1, "ranking_features": features})
    offset = len(result)
    result.extend({**row, "rank": offset + i} for i, row in enumerate(unsupported, 1))
    return result, boundaries


def localize(debug, base, *, mode="bidirectional"):
    if not TIMEOUT.search(debug.failure["message"]):
        return list(base), {"status": "UNBOUND", "groups": []}
    waits, starts, check = anchors(debug)
    roots = sorted({root for a in waits for root in selection_bits(a, debug.graph)}, key=stable)
    if debug.wave:
        # Preserve an existing dynamic ranking when any relevant known sample
        # exists, or the original waveform analysis supplies another usable seed.
        when = debug.observed_failure_time_fs
        for name in {r[0] for r in roots} | set(debug.seeds):
            value = debug.slicer.value(name, None, when, False) if when is not None else None
            if value and set(value) <= {"0", "1"}:
                return list(base), {"status": "VALID_WAVEFORM", "groups": []}
    status = "NO_VALID_SAMPLE" if debug.wave else "NO_WAVEFORM"
    if not roots:
        return list(base), {"status": "UNBOUND", "observability": status, "groups": []}
    backwards, ba = walk(debug.graph, roots)
    forward_roots = sorted({root for a in starts for root in selection_bits(a, debug.graph)}, key=stable)
    forwards, fa = walk(debug.graph, forward_roots, forward=True)
    ranking, groups = rerank(base, backwards, forwards, mode=mode, event_id=debug.failure["event_id"], evidence_id=check.get("evidence_id"))
    return ranking, {"status": status, "groups": [{"span": span, "bounds": bounds} for span, bounds in groups.items()],
                     "lifecycle": lifecycle(debug.store.events, debug.failure), "wait_anchors": waits, "request_anchors": starts,
                     "backward": ba, "forward": fa, "claim": "STATIC_HYPOTHESIS"}
