"""Phase 21 static hypotheses, identity uncertainty and unchanged fallback."""
from types import SimpleNamespace

import pytest

from runtime.hardware.graph_store import DependencyGraph
from runtime.v12.static_localization import lifecycle, localize, rerank, walk


def event(n, tag, message):
    return {"start_line": n, "event_id": str(n), "tag": tag, "message": message}


def failure(message="request_id=7 timeout"):
    return event(10, "FAILURE", message)


@pytest.mark.parametrize("events,status,count", [
    ([event(1, "LAUNCH", "request_id=7")], "BOUND_ID", 1),
    ([event(1, "LAUNCH", "request_id=7"), event(2, "CANCEL", "request_id=7")], "UNBOUND", 0),
    ([event(1, "LAUNCH", "request_id=7"), event(2, "DONE", "request_id=7")], "UNBOUND", 0),
    ([event(1, "LAUNCH", "request_id=7"), event(2, "LAUNCH", "request_id=7")], "AMBIGUOUS", 2),
    ([event(1, "LAUNCH", "request_id=7"), event(2, "DONE", "request_id=7"), event(3, "LAUNCH", "request_id=7")], "BOUND_ID", 1),
    ([event(1, "LAUNCH", "request_id=8")], "UNBOUND", 0),
    ([event(1, "LAUNCH", "request_id=7"), event(2, "RESET", "reset")], "AMBIGUOUS", 1),
    ([event(1, "LAUNCH", "request_id=7"), event(2, "PROGRESS", "request_id=7")], "BOUND_ID", 1),
])
def test_lifecycle(events, status, count):
    result = lifecycle(events, failure())
    assert result["status"] == status and len(result["possible_requests"]) == count


def test_no_id_keeps_all_possible_requests():
    result = lifecycle([event(1, "LAUNCH", "op=0x35 eng=1"), event(2, "LAUNCH", "op=0x35 eng=2")], failure("op=0x35 did not finish"))
    assert result["status"] == "AMBIGUOUS" and len(result["possible_requests"]) == 2


def row(n):
    return {"path": "toy.sv", "start_line": n, "end_line": n, "rank": n, "score": 0}


def point(distance=1, control=True):
    return {"distance": distance, "control": control, "roots": {0}, "path": ()}


def test_stable_tie_bounds_and_no_dynamic_assertion():
    base = [row(n) for n in range(1, 6)]
    back = {("toy.sv", i, i): point() for i in (3, 4, 5)}
    front = {("toy.sv", i, i): point() for i in (4, 5)}
    ranked, bounds = rerank(base, back, front, mode="bidirectional")
    assert [r["start_line"] for r in ranked] == [4, 5, 3, 1, 2]
    assert [r["rank"] for r in ranked] == [1, 2, 3, 4, 5]
    assert bounds[("toy.sv", 4, 4)] == bounds[("toy.sv", 5, 5)] == [1, 2]
    assert ranked[0]["ranking_features"]["traces"]["static"]["basis"] == "STATIC_HYPOTHESIS"
    assert ranked[0]["ranking_features"]["traces"]["static"]["uncertain"] is True


@pytest.mark.parametrize("mode", ["off", "backward", "bidirectional"])
def test_no_evidence_exact_fallback(mode):
    base = [row(1), row(2)]
    assert rerank(base, {}, {}, mode=mode) == (base, {})


def test_non_timeout_fallback():
    base = [row(1)]
    debug = SimpleNamespace(failure=failure("data mismatch"))
    assert localize(debug, base)[0] == base


def test_instance_and_bit_isolation():
    graph = DependencyGraph()
    graph.nodes = {n: {"width": 2, "kind": "SIGNAL"} for n in ("top.u.busy", "top.u.state", "top.v.state", "top.u.other")}
    graph.edge("top.u.state", "top.u.busy", "CONTROL", location=row(1), target_select={"kind": "element", "index": "1"})
    graph.edge("top.v.state", "top.u.busy", "CONTROL", location=row(2))
    graph.edge("top.u.other", "top.u.busy", "CONTROL", location=row(3), target_select={"kind": "element", "index": "0"})
    points, _ = walk(graph, [("top.u.busy", (1, 1))])
    assert set(points) == {("toy.sv", 1, 1)}


def test_static_only_direct_controls():
    base = [row(1), row(2)]
    ranking, _ = rerank(base, {("toy.sv", 2, 2): point(control=False)}, {}, mode="backward")
    assert ranking == base


@pytest.mark.parametrize("scenario,with_wave,known,has_wait,expected", [
    ("permanent_stall", False, False, True, "NO_WAVEFORM"),
    ("legal_backpressure", False, False, True, "NO_WAVEFORM"),
    ("request_cancelled", False, False, True, "NO_WAVEFORM"),
    ("no_progress_record", False, False, True, "NO_WAVEFORM"),
    ("valid_dynamic_sample", True, True, True, "VALID_WAVEFORM"),
    ("unknown_dynamic_sample", True, False, True, "NO_VALID_SAMPLE"),
    ("unmapped_wait", False, False, False, "UNBOUND"),
])
def test_public_wait_retrieval_scenarios(monkeypatch, scenario, with_wave, known, has_wait, expected):
    from runtime.v12 import static_localization as static
    graph = DependencyGraph()
    graph.nodes = {s: {"width": 1, "kind": "SIGNAL"} for s in ("top.start", "top.busy", "top.clear")}
    graph.edge("top.start", "top.clear", "DATA", location=row(1))
    graph.edge("top.clear", "top.busy", "CONTROL", location=row(2))
    base = [row(1), row(2)]
    debug = SimpleNamespace(graph=graph, wave=object() if with_wave else None, seeds=["top.busy"],
        slicer=SimpleNamespace(value=lambda *args: "1" if known else "x"), observed_failure_time_fs=20,
        failure=failure(), store=SimpleNamespace(events=[]))
    monkeypatch.setattr(static, "anchors", lambda _: ([{"signal": "top.busy"}] if has_wait else [],
                        [{"signal": "top.start"}] if has_wait else [], {"evidence_id": "checker"}))
    ranked, audit = static.localize(debug, base)
    assert audit["status"] == expected
    if expected in {"VALID_WAVEFORM", "UNBOUND"}:
        assert ranked == base
    else:
        assert ranked[0]["start_line"] == 2 and audit["claim"] == "STATIC_HYPOTHESIS"
        assert ranked[0]["ranking_features"]["traces"]["static"]["uncertain"] is True
