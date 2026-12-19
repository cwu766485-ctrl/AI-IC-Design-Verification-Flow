"""Synthetic gateway receipts without models, simulators or answer artifacts."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from runtime.evidence.context_budget import cost
from runtime.evidence.evidence_store import EvidenceStore
from runtime.hardware_debug import HardwareDebug
from runtime.phase17 import sha
from tools.efficient.brief import View
from tools.final_trial.view import make_view
from tools.final_trial_replay import _coverage, _deliver, history, measure


@pytest.fixture
def base(tmp_path):
    (tmp_path / "source").mkdir()
    files = {"failure.log": "public failure", "source/demo.v": "0123456789\n" * 100}
    for path, body in files.items():
        (tmp_path / path).write_text(body)
    debug = HardwareDebug.__new__(HardwareDebug)
    debug.root = tmp_path
    debug.store = EvidenceStore(tmp_path)
    debug.challenge = {"challenge_id": "demo", "inputs": {
        path: sha256(body.encode()).hexdigest() for path, body in files.items()}}
    debug.failure = {"event_id": debug.store.add_span("failure.log", 1, 1), "time_ns": 1}
    debug.ranking = []
    debug.init_delivery_state()
    debug.max_total_estimate = 100000
    return View(debug, {"items": []})


def cite(lo, hi, limit=500):
    return {"action": "cite", "limit": limit,
            "ranges": [{"path": "source/demo.v", "start_line": lo, "end_line": hi}]}


def test_history_retry_and_complete_coverage(base):
    queries = [{"action": "brief"}, cite(1, 98), {"action": "state"}, cite(1, 2), cite(96, 105)]
    original = deepcopy(base)
    rows = [(q, _deliver(original, q)) for q in queries]
    old = measure(deepcopy(base), rows, "original")
    first = measure(make_view(deepcopy(base)), rows, "first_page")
    full = measure(make_view(deepcopy(base)), rows, "all_pages")
    assert old["requests"] == 3 and old["failed"] == 2 and old["complete"] == 1
    assert old["budget_rejections"] == old["tool_failures"] == 1
    assert first["extra_calls"] == first["failed"] == 0 and first["partial"] == 1
    assert full["eof_clipped"] == 1 and full["extra_calls"] > 0 and full["extra_page_bytes"] > 0
    assert full["complete"] == full["requests"] == full["success"] == 3
    assert full["requested_lines"] == full["delivered_lines"] == 105
    assert old["delivered_lines"] < first["delivered_lines"] < full["delivered_lines"]
    assert old["cite_bytes"] < first["cite_bytes"] < full["cite_bytes"]
    assert full["max_reply_bytes"] <= 500 and base.debug.total_estimate == 0


def test_drift_is_not_an_improvement(base):
    brief = {"action": "brief"}
    bad = deepcopy(base).query(brief)
    bad["text"] = "different delivery"
    with pytest.raises(ValueError, match="drift"):
        measure(base, [(brief, bad)], "original")


@pytest.mark.parametrize("bad", ["text", "cursor", "alias"])
def test_page_coverage_requires_complete_authentic_excerpt(base, bad):
    view, query = make_view(base), cite(1, 98)
    page = view.query(query)
    if bad == "text":
        page["text"] = page["text"].replace("0123456789", "bogus")
    elif bad == "cursor":
        page["next_ranges"][0]["start_line"] += 1
    else:
        base.debug.exact_delivered.clear()
    with pytest.raises(ValueError):
        _coverage(view, page, query["ranges"].copy())


def test_history_stops_before_validation_and_rejects_drift(tmp_path):
    exchange = tmp_path / "arm-c/exchange"
    private = tmp_path / "private-c"
    responses = private / "evidence-responses"
    for directory in (exchange, responses):
        directory.mkdir(parents=True)
    name = "1" * 32
    query = {"action": "brief"}
    reply = {"status": "PASS", "text": "fixture"}
    trusted = responses / (name + ".json")
    trusted.write_text(json.dumps(reply))
    (exchange / ("evidence-request-" + name)).write_text(json.dumps(query))
    (exchange / ("evidence-reply-" + name)).write_bytes(trusted.read_bytes())
    rows = [{"request": query, "id": name, "status": "PASS",
             "reply_sha256": sha(trusted), "reply_cost_estimate": cost(reply)},
            {"request": {"action": "validate"}, "id": "never-read"}]
    queries = private / "hardware-queries.json"
    queries.write_text(json.dumps(rows))
    (private / "experiment.json").write_text(json.dumps({
        "arm": "C", "budget": {}, "hardware_config_sha256": "config",
        "packet_sha256": "packet", "hardware-queries.json_sha256": sha(queries)}))
    args = (tmp_path, "C", {"budget": {}}, {"packet": "packet", "config": "config"})
    assert history(*args) == ([(query, reply)], sha(queries))
    trusted.write_text("changed")
    with pytest.raises(ValueError, match="changed"):
        history(*args)


def test_incremental_requests_match_every_line_with_smaller_printed_output(base):
    from tools.final_trial_replay import incremental
    queries = [{"action": "brief"}, cite(1, 50, 1200), cite(1, 50, 1200), cite(35, 60, 1200)]
    rows = [(q, {}) for q in queries]
    plain, delta = [incremental(make_view(deepcopy(base)), rows, reuse) for reuse in (False, True)]
    assert plain["requested_lines"] == delta["requested_lines"] == 126
    assert delta["new_lines"] == 60 and delta["reused_lines"] == 66
    assert delta["gateway_calls"] == 2 and delta["entirely_reused"] == 1
    assert delta["hint_bytes"] > 0 and delta["printed_bytes"] < plain["printed_bytes"]


def test_previously_unseen_lines_cannot_be_omitted(base, monkeypatch):
    from tools import final_trial_replay as replay
    monkeypatch.setattr(replay, "focus_plan", lambda *args: ([], "SEEN E1 failure.log:1-1\n", 400))
    with pytest.raises(ValueError, match="lost requested"):
        replay.incremental(make_view(base), [({"action": "brief"}, {}), (cite(1, 2), {})], True)
