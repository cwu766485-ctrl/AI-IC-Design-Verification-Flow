"""Citable, bounded views of a frozen packet. No ranking or label access here."""
from copy import copy
from pathlib import Path

from runtime.evidence.context_budget import cost
from runtime.hardware_debug import EvidenceBudgetExceeded
from runtime.phase16f import canonical_sha, items_from
from runtime.phase16q import QUERIES


def initial(debug):
    # Computing a view must not mark the undisplayed original packet delivered.
    isolated = copy(debug)
    isolated.init_delivery_state()
    return isolated.query(QUERIES[0])


class View:
    def __init__(self, debug, first):
        self.debug = debug
        self.first = first
        self.aliases = {}

    def render(self, query):
        debug = self.debug
        brief = query["action"] == "brief"
        limit = 12000 if brief else query.get("limit", 4500)
        if type(limit) is not int or not 1 <= limit <= 16000:
            raise ValueError("invalid limit")
        reply = {"status": "PASS", "text": ""}
        additions = {}
        previous = {v: k for k, v in self.aliases.items()}

        def add(identifier, title, *, optional=False):
            ref = debug.store.resolve(identifier)
            alias = previous.get(identifier) or f"E{len(previous)+1}"
            lines = ref["excerpt"].split("\n")
            text = f"{alias} {title} {ref['path']}:{ref['start_line']}-{ref['end_line']}\n"
            text += "".join(f"{n}: {s}\n" for n, s in enumerate(lines, ref["start_line"]))
            candidate = {**reply, "text": reply["text"] + text}
            if cost(candidate) > limit:
                if optional:
                    return False
                raise EvidenceBudgetExceeded("request fewer lines")
            previous[identifier] = alias
            additions[alias] = identifier
            reply.update(candidate)
            return True

        def source(path, start, end, title, *, optional=False):
            if (path not in debug.challenge["inputs"] or
                    not (path in {"design_spec.md", "failure.log"} or
                         (path.startswith("source/") and Path(path).suffix.lower()
                          not in {".vcd", ".fst", ".vpd", ".fsdb"})) or
                    type(start) is not int or type(end) is not int or not 1 <= start <= end <= start + 159):
                raise ValueError("only sealed text ranges of 1-160 lines")
            return add(debug.store.add_span(path, start, end), title, optional=optional)

        if brief:
            reply["text"] = f"Challenge {debug.challenge['challenge_id']} | observed time ns {debug.failure.get('time_ns')}\n"
            add(debug.failure["event_id"], "first public failure")
            for item in items_from(self.first):
                if item["kind"] == "FAILURE" and item["id"] not in previous:
                    add(item["id"], "related log", optional=True)
                    break
            spec = "design_spec.md"
            if spec in debug.challenge["inputs"]:
                size = len((debug.root / spec).read_text(errors="replace").splitlines())
                if size:
                    source(spec, 1, min(size, 8), "public spec", optional=True)
            # Only original E5 spans carry a rank. Nearby source is displayed
            # separately, with its own exact citation, never scored as a hit.
            ranked = [item for item in items_from(self.first) if item["kind"] == "RTL"]
            for i, item in enumerate(ranked[:5]):
                content = item["content"]
                title = f"hypothesis #{content['rank']}"
                for kind, event in (content.get("traces") or {}).items():
                    title += (f" | {kind} {event.get('signal','?')} "
                              f"at {event.get('trace_time_fs','?')} fs ({event.get('basis','?')})")
                if not add(item["id"], title, optional=True):
                    continue
                if i == 0:
                    ref = debug.store.resolve(item["id"])
                    path, start, end = ref["path"], ref["start_line"], ref["end_line"]
                    length = len((debug.root / path).read_text(errors="replace").splitlines())
                    if start > 1:
                        source(path, max(1, start-12), start-1, "context before #1", optional=True)
                    if end < length:
                        source(path, end+1, min(end+12, length), "context after #1", optional=True)
        else:
            ranges = query["ranges"]
            if not isinstance(ranges, list) or not 1 <= len(ranges) <= 12:
                raise ValueError("invalid range count")
            for row in ranges:
                source(row["path"], row["start_line"], row["end_line"], "requested")
        total = debug.total_estimate + cost(reply)
        if debug.max_total_estimate is not None and total > debug.max_total_estimate:
            raise EvidenceBudgetExceeded("session limit")
        for alias, identifier in additions.items():
            ref = debug.store.references[identifier]
            if alias not in self.aliases:
                debug.exact_ranges.append((ref["path"], ref["start_line"], ref["end_line"]))
            debug.delivered.add(identifier)
            debug.exact_delivered.add(identifier)
            debug.sent.add(identifier)
        self.aliases.update(additions)
        debug.total_estimate = total
        debug.query_count += 1
        return reply

    def query(self, query):
        if query["action"] in {"brief", "cite"}:
            return self.render(query)
        return self.debug.query(query)

    def materialize(self, report):
        # No model-authored diagnosis, time, class, signal or fix is inferred.
        details = dict(report["diagnosis_details"])
        ids = details["evidence_ids"]
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ValueError("invalid citation list")
        details["evidence_ids"] = [self.aliases.get(i, i) for i in ids]
        return self.debug.materialize({**report, "diagnosis_details": details})


def build(packet, config, cache, mode):
    from runtime.basic_debug import BasicDebug
    from runtime.hardware_debug import HardwareDebug
    if mode == "basic":
        debug = BasicDebug(packet, config)
    elif mode == "hardware":
        # Only in a dedicated one-session interpreter. Restore all bindings
        # before exposing results. No substitution in the evaluator.
        from unittest.mock import patch
        from runtime import waveform
        from runtime.hardware import graph_cache
        from runtime.localization import obligation_trace
        from tools.efficient import fast_graph, fast_vcd
        with (patch.object(graph_cache, "load_or_build", fast_graph.load_or_build),
              patch.object(waveform, "read_vcd", fast_vcd.read_vcd),
              patch.object(obligation_trace, "read_vcd", fast_vcd.read_vcd)):
            debug = HardwareDebug(packet, config, cache_dir=cache)
    else:
        raise ValueError("this trial has only C and D")
    return View(debug, initial(debug))


def fingerprints(view):
    return {"ranking_sha256": canonical_sha(view.debug.ranking),
            "initial_sha256": canonical_sha(view.first)}
