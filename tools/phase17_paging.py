"""Offline opt-in paging for exact cite replies. Does not change registered code."""
from copy import copy
from hashlib import sha256
from pathlib import Path
from shlex import quote

from runtime.evidence.context_budget import cost
from runtime.evidence.evidence_store import EvidenceStore
from runtime.hardware_debug import EvidenceBudgetExceeded
from tools.efficient.brief import View


class _TextSnapshot(EvidenceStore):
    """Read and verify each requested text once, even for multiple fitting trials."""

    def __init__(self, debug):
        super().__init__(debug.root)
        self.seals = debug.challenge["inputs"]
        self.lines = {}

    def check(self, path):
        if (not isinstance(path, str) or not path or path not in self.seals
                or Path(path).as_posix() != path or ".." in Path(path).parts
                or any(ord(c) < 32 for c in path)
                or not (path in {"design_spec.md", "failure.log"} or path.startswith("source/"))
                or Path(path).suffix.lower() in {".vcd", ".fst", ".vpd", ".fsdb"}):
            raise ValueError("expected sealed public text")
        if path not in self.lines:
            source = self.public_path(path)
            if source.resolve() != source:
                raise ValueError("linked source")
            raw = source.read_bytes()
            if sha256(raw).hexdigest() != self.seals[path]:
                raise ValueError("source seal mismatch")
            if b"\0" in raw:
                raise ValueError("binary input")
            self.lines[path] = raw.decode("utf-8").splitlines()
        return len(self.lines[path])

    def add_span(self, path, start, end):
        if not 1 <= start <= end <= len(self.lines[path]):
            raise ValueError("invalid page")
        return self.register_reference({"path": path, "start_line": start,
                                        "end_line": end, "sha256": self.seals[path]})

    def resolve(self, identifier):
        ref = self.references[identifier]
        path, lo, hi = ref["path"], ref["start_line"], ref["end_line"]
        return {"path": path, "start_line": lo, "end_line": hi,
                "excerpt": "\n".join(self.lines[path][lo-1:hi])}


def _validate(store, ranges):
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= 12:
        raise ValueError("expected 1-12 ranges")
    checked, eof = [], {}
    for row in ranges:
        if not isinstance(row, dict):
            raise ValueError("invalid cite range")
        path, lo, hi = (row.get(k) for k in ("path", "start_line", "end_line"))
        if type(lo) is not int or type(hi) is not int or not 1 <= lo <= hi:
            raise ValueError("expected a positive ordered inclusive range")
        last = store.check(path)
        if lo > last:
            raise ValueError("start past EOF")
        if hi > last:
            eof[path] = last
        checked.append({"path": path, "start_line": lo, "end_line": min(hi, last)})
    return checked, eof


def _candidates(store, ranges, cap):
    """Longest ordered prefix first. Raw escaped line bytes are a lower bound.

    Do not assume monotonic cost when an entire range drops off the cursor or
    the last printed alias is reused from an earlier request.
    """
    ends = []
    remaining = cap
    for i, row in enumerate(ranges):
        page_end = min(row["end_line"], row["start_line"] + 159)
        for n in range(row["start_line"], page_end + 1):
            line = store.lines[row["path"]][n-1]
            remaining -= cost(f"{n}: {line}\n") - 2
            if remaining < 0:
                break
            ends.append((i, n))
        if remaining < 0 or page_end < row["end_line"]:
            break
    for i, n in reversed(ends):
        row = ranges[i]
        rest = ranges[i+1:]
        if n < row["end_line"]:
            rest = [{**row, "start_line": n+1}, *rest]
        yield [*ranges[:i], {**row, "end_line": n}], rest


def _notes(reply, rest, eof, cap):
    if eof:
        reply["eof"] = eof
        for path, n in eof.items():
            reply["text"] += f"EOF {quote(path)}:{n}\n"
    if rest:
        reply["next_ranges"] = rest
        args = [quote(f"{r['path']}:{r['start_line']}-{r['end_line']}") for r in rest]
        limit = f" --limit {cap}" if cap != 4500 else ""
        reply["text"] += "NEXT ./aicflow lines " + " ".join(args) + limit + "\n"


class PagingView(View):
    """Use instead of View only in the offline experiment."""

    @classmethod
    def wrap(cls, existing):
        view = cls(existing.debug, existing.first)
        view.aliases = existing.aliases
        return view

    def render(self, query):
        if query["action"] != "cite":
            return super().render(query)
        cap = query.get("limit", 4500)
        if type(cap) is not int or not 1 <= cap <= 16000:
            raise ValueError("invalid limit")
        debug = self.debug
        store = _TextSnapshot(debug)
        ranges, eof = _validate(store, query.get("ranges"))
        if debug.max_total_estimate is not None:
            cap = min(cap, debug.max_total_estimate - debug.total_estimate)

        # Run the original renderer on an isolated store and delivery state.
        # Neither a rejected page nor a pending tail gets an alias or receipt.
        for prefix, rest in _candidates(store, ranges, cap):
            staged = copy(debug)
            store.references = {}
            staged.store = store
            for attr in ("delivered", "exact_delivered", "sent", "exact_ranges"):
                setattr(staged, attr, copy(getattr(debug, attr)))
            trial = View(staged, self.first)
            trial.aliases = self.aliases.copy()
            try:
                reply = trial.render({"action": "cite", "ranges": prefix, "limit": cap})
            except EvidenceBudgetExceeded:
                continue
            _notes(reply, rest, eof, cap)
            size = cost(reply)
            if size > cap:
                continue
            debug.store.references.update(store.references)
            self.aliases.update(trial.aliases)
            for attr in ("delivered", "exact_delivered", "sent", "exact_ranges"):
                setattr(debug, attr, getattr(staged, attr))
            debug.query_count = staged.query_count
            debug.total_estimate += size
            return reply
        raise EvidenceBudgetExceeded("no complete line fits with continuation and remaining session budget")
