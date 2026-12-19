"""Synthetic-only paging checks, no simulator, campaign or model required."""
from copy import deepcopy
from hashlib import sha256

import pytest

from tools.phase17_paging import PagingView
from runtime.evidence.context_budget import cost, encoded
from runtime.evidence.evidence_store import EvidenceStore
from runtime.hardware_debug import EvidenceBudgetExceeded, HardwareDebug
from tools.efficient.brief import View


def make(tmp_path, cls=PagingView):
    binary = b"text\x00binary"
    files = {"source/unit.sv": "".join(f'assign q{i} = "数据\\n"; // {i}\r\n' for i in range(1, 361)).encode(),
             "source/two words.v": b"line 1\nline 2\nline 3", "failure.log": b"checker failed\n",
             "source/data.sv": binary, "source/sample.vcd": b"not a text source",
             "source/bad.sv": b"\xff\xfe", "source/giant.sv": b"x" * 10000}
    (tmp_path / "source").mkdir(exist_ok=True)
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    debug = HardwareDebug.__new__(HardwareDebug)
    debug.root = tmp_path
    debug.store = EvidenceStore(tmp_path)
    debug.challenge = {"challenge_id": "fixture", "inputs": {k: sha256(v).hexdigest() for k, v in files.items()}}
    debug.failure = {"event_id": debug.store.add_span("failure.log", 1, 1)}
    debug.init_delivery_state()
    return cls(debug, {"items": []})


def row(start=1, end=2, path="source/unit.sv"):
    return {"path": path, "start_line": start, "end_line": end}


def request(*rows, limit=4500):
    return {"action": "cite", "ranges": list(rows), "limit": limit}


def state(view):
    d = view.debug
    return deepcopy((view.aliases, d.store.references, d.exact_ranges, d.delivered, d.exact_delivered,
                     d.sent, d.query_count, d.total_estimate))


def test_unchanged_reply_and_aliases(tmp_path):
    old = make(tmp_path, View)
    new = make(tmp_path)
    for req in ({"action": "brief"}, request(row(), row(1, 1, "failure.log")), request(row())):
        assert encoded(new.query(req)) == encoded(old.query(req))
        assert state(new) == state(old)
    upgraded = PagingView.wrap(old)
    assert upgraded.query(request(row()))["text"].startswith("E2 requested")
    assert upgraded.aliases is old.aliases


def test_serialized_cap_complete_lines_and_machine_continuation(tmp_path):
    view = make(tmp_path)
    part = [row(3, 64), row(2, 3, "source/two words.v")]
    target = [(r["path"], n) for r in part for n in range(r["start_line"], r["end_line"] + 1)]
    observed = []
    total = 0
    for page in range(100):
        reply = view.query(request(*part, limit=620))
        total += cost(reply)
        assert 0 < cost(reply) <= 620
        assert view.debug.total_estimate == total
        assert view.debug.query_count == page + 1
        for alias, identifier in view.aliases.items():
            if f"{alias} requested " not in reply["text"].splitlines()[0] and f"\n{alias} requested " not in reply["text"]:
                continue
            ref = view.debug.store.resolve(identifier)
            for n, line in enumerate(ref["excerpt"].split("\n"), ref["start_line"]):
                assert f"{n}: {line}\n" in reply["text"]
                observed.append((ref["path"], n))
        part = reply.get("next_ranges", [])
        if not part:
            break
        assert "NEXT ./aicflow lines" in reply["text"] and "--limit 620" in reply["text"]
    assert observed == target
    old = view.aliases.copy()
    ref = view.debug.store.resolve(old["E1"])
    again = view.query(request(row(ref["start_line"], ref["end_line"])))
    assert again["text"].startswith("E1 requested")
    assert old == view.aliases


def test_page_over_160_and_eof(tmp_path):
    view = make(tmp_path)
    q = request(row(1, 390), limit=16000)
    for start, end in ((1, 160), (161, 320), (321, 360)):
        result = view.query(q)
        assert cost(result) <= 16000
        assert view.debug.exact_ranges[-1] == ("source/unit.sv", start, end)
        if start == 1:
            assert result["eof"] == {"source/unit.sv": 360}
            assert "EOF source/unit.sv:360" in result["text"]
        if end < 360:
            assert result["next_ranges"] == [row(end + 1, 360)]
            q = request(*result["next_ranges"], limit=16000)
        else:
            assert "next_ranges" not in result


@pytest.mark.parametrize("bad", [
    row(361, 400), row(-1, 100), row(True, 2), row(8, 7), row(1, 2, "source/../failure.log"),
    row(1, 2, "secret.txt"), row(1, 1, "source/data.sv"), row(1, 1, "source/sample.vcd"),
    row(1, 1, "source/bad.sv"), None,
])
def test_reject_invalid_tail_and_rollback(tmp_path, bad):
    view = make(tmp_path)
    view.query(request(row()))
    before = state(view)
    with pytest.raises(ValueError):
        view.query(request(row(3, 300), bad, limit=620))
    assert state(view) == before


def test_rejected_budget_never_registers_partial_evidence(tmp_path):
    view = make(tmp_path)
    before = state(view)
    for q in (request(row(1, 1, "source/giant.sv")), request(row(1, 40), limit=120)):
        with pytest.raises(EvidenceBudgetExceeded):
            view.query(q)
        assert state(view) == before
    view.debug.max_total_estimate = 540
    reply = view.query(request(row(2, 70)))
    assert cost(reply) <= 540 and reply["next_ranges"]
    before = state(view)
    with pytest.raises(EvidenceBudgetExceeded):
        view.query(request(*reply["next_ranges"]))
    assert state(view) == before


def test_source_drift_rejected(tmp_path):
    view = make(tmp_path)
    before = state(view)
    (tmp_path / "source/unit.sv").write_text("different\n")
    with pytest.raises(ValueError, match="seal"):
        view.query(request(row()))
    assert state(view) == before


def test_one_step_replay_does_not_spend_hypothetical_pages(tmp_path):
    from tools.phase17_page_replay import replay
    from runtime.phase17 import sha

    private = tmp_path / "private"
    folder = private / "evidence-responses"
    folder.mkdir(parents=True)
    source = make(tmp_path, View)
    actual = []
    for i, query in enumerate(({"action":"brief"}, request(row(1,150),limit=520), request(row(140,141)))):
        key = f"{i:032x}"
        try:
            response = source.query(query)
        except EvidenceBudgetExceeded:
            response = {"status":"BUDGET_EXCEEDED"}
        path = folder / (key + ".json")
        path.write_text(encoded(response))
        actual.append({"id":key, "request":query, "reply_cost_estimate":cost(response),
                       "status":response["status"], "reply_sha256":sha(path)})
    old = make(tmp_path, View)
    observed = replay(old, private, actual)
    assert observed["original_ok"] == observed["budget_rejections"] == 1
    assert observed["pages_returned"] == 2 and observed["unchanged_ok"] == 1
    assert old.aliases == source.aliases
    assert old.debug.total_estimate == source.debug.total_estimate
    actual[-1]["reply_sha256"] = "changed"
    with pytest.raises(ValueError):
        replay(make(tmp_path, View), private, actual)
