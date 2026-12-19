"""Short, exact public citations over the unchanged R12/E5 packet."""
from runtime.evidence.context_budget import cost
from runtime.hardware_debug import EvidenceBudgetExceeded
from runtime.phase16f import items_from
from tools.phase17_paging import PagingView, _TextSnapshot


def _trace(content, failure, original, snapshot):
    """One bound observation, never an inferred cause or a new citation."""
    for family, event in sorted((content.get("traces") or {}).items()):
        signal = event.get("signal")
        when = event.get("trace_time_fs")
        basis = event.get("basis")
        if (event.get("uncertain") or event.get("event_id") != failure
                or type(when) is not int or when < 0
                or basis not in {"blocking explanation", "public obligation"}
                or not isinstance(signal, str) or not signal or not signal.isprintable()
                or not family.isidentifier()):
            continue
        ref = original.references.get(event.get("evidence_id"))
        if not ref or ref["path"] != "design_spec.md":
            continue
        length = snapshot.check(ref["path"])
        if (ref["sha256"] == snapshot.seals[ref["path"]]
                and 1 <= ref["start_line"] <= ref["end_line"] <= length):
            return f" | {family} {signal.rsplit('.', 1)[-1]} @{when}fs ({basis})"
    return ""


class CompactView(PagingView):
    """Only brief changes. Explicit rereads and batched continuation stay available."""

    def render(self, query):
        if query["action"] != "brief":
            return super().render(query)
        debug = self.debug
        snapshot = _TextSnapshot(debug)
        aliases = {identifier: alias for alias, identifier in self.aliases.items()}
        shown = {}
        reply = {"status": "PASS", "text": (
            f"Challenge {debug.challenge['challenge_id']} | observed time ns {debug.failure.get('time_ns')}\n"
        )}

        def add(identifier, title, *, required=False):
            ref = snapshot.references.get(identifier) or debug.store.references[identifier]
            path, lo, hi = ref["path"], ref["start_line"], ref["end_line"]
            length = snapshot.check(path)
            if ref["sha256"] != snapshot.seals[path] or not 1 <= lo <= hi <= length:
                raise ValueError("invalid frozen reference")
            if any(path == prev["path"] and lo <= prev["end_line"] and prev["start_line"] <= hi
                   for prev in shown.values()):
                return False
            alias = aliases.get(identifier) or f"E{len(aliases) + 1}"
            block = f"{alias} {title} {path}:{lo}-{hi}\n"
            block += "".join(f"{n}: {snapshot.lines[path][n-1]}\n" for n in range(lo, hi + 1))
            if cost({**reply, "text": reply["text"] + block}) > 12000:
                if required:
                    raise EvidenceBudgetExceeded("required brief citation exceeds budget")
                return False
            reply["text"] += block
            aliases[identifier] = alias
            shown[identifier] = ref
            return True

        failure = debug.failure["event_id"]
        add(failure, "first public failure", required=True)
        spec = "design_spec.md"
        if spec in snapshot.seals and (length := snapshot.check(spec)):
            add(snapshot.add_span(spec, 1, min(length, 8)), "public spec")

        # C never inspects a graph or derives hypotheses. D reads only the
        # delivered packet order, not additional candidates from the engine.
        if debug.ranking:
            ranked = [row for row in items_from(self.first) if row["kind"] == "RTL"]
            for index, row in enumerate(ranked[:3]):
                content = row["content"]
                title = f"hypothesis #{content['rank']}"
                if index == 0:
                    title += _trace(content, failure, debug.store, snapshot)
                add(row["id"], title, required=index == 0)
                if index == 0:
                    ref = shown[row["id"]]
                    path, lo, hi = ref["path"], ref["start_line"], ref["end_line"]
                    length = len(snapshot.lines[path])
                    if lo > 1:
                        add(snapshot.add_span(path, max(1, lo-5), lo-1), f"context before #{content['rank']}")
                    if hi < length:
                        add(snapshot.add_span(path, hi+1, min(hi+5, length)), f"context after #{content['rank']}")

        total = debug.total_estimate + cost(reply)
        if debug.max_total_estimate is not None and total > debug.max_total_estimate:
            raise EvidenceBudgetExceeded("session limit")
        # Only exact, visible ranges receive a receipt. Nothing is committed
        # before the final serialized-size and source checks have passed.
        debug.store.references.update(shown)
        for identifier, ref in shown.items():
            alias = aliases[identifier]
            if alias not in self.aliases:
                debug.exact_ranges.append((ref["path"], ref["start_line"], ref["end_line"]))
            self.aliases[alias] = identifier
        debug.sent.update(shown)
        debug.delivered.update(shown)
        debug.exact_delivered.update(shown)
        debug.total_estimate = total
        debug.query_count += 1
        return reply


def make_view(base_view):
    return CompactView.wrap(base_view)
