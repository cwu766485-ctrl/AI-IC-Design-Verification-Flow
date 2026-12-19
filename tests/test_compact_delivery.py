"""Synthetic E5 queries, using the production store, packet and verifier."""

from copy import deepcopy

import pytest

from runtime.evidence.context_budget import cost, item_id
from runtime.evidence.evidence_packet import candidate, packet, rtl_candidates
from runtime.evidence.evidence_store import EvidenceStore
from runtime.hardware_debug import EvidenceBudgetExceeded, HardwareDebug
from runtime.phase16f import exact_delivery, items_from


def _session(root, mode):
    debug = HardwareDebug.__new__(HardwareDebug)
    debug.store = EvidenceStore(root)
    debug.config = {"evidence_mode": mode}
    debug.challenge = {"inputs": ["source/unit.sv"]}
    debug.ranking_mode = "single_temporal"
    debug.wave = None
    debug.protocol_events = []
    debug.seeds = ["example.data"]
    debug.failure = {"event_id": "EVT_1", "time_ns": 1}
    debug.store.references["EVT_1"] = debug.store.references[debug.store.add_span("failure.log", 1, 1)]
    debug.ranking = [
        {
            "path": "unit.sv",
            "start_line": k,
            "end_line": k,
            "rank": k,
            "score": 1 / k,
            "signals": ["example.data", "example.valid"],
            "reasons": ["evaluated guard", "observed write"],
            "ranking_features": {"traces": {"local": {"basis": "sample", "event_id": "EVT_1"}}},
        }
        for k in range(1, 251)
    ]
    spec = debug.store.add_span("design_spec.md", 1, 1)
    debug.candidates = [
        candidate("FAILURE", debug.failure, 1, identifier="EVT_1", mandatory=True),
        candidate("SPEC", debug.store.resolve(spec), 0.8, identifier=spec, mandatory=True),
        *rtl_candidates(debug.store, debug.ranking[:200]),
    ]
    debug.init_delivery_state()
    return debug


@pytest.fixture
def root(tmp_path):
    (tmp_path / "source").mkdir()
    (tmp_path / "source/unit.sv").write_text(
        "".join(f"assign out_{k} = in_{k}; // 数据 {k}\n" for k in range(1, 251))
    )
    (tmp_path / "failure.log").write_text("error\n")
    (tmp_path / "design_spec.md").write_text("Input data forwarded.\n")
    return tmp_path


def test_compact_both_queries_are_exact_and_incremental(root):
    old = _session(root, "E1")
    new = _session(root, "E5")
    original = deepcopy(new.candidates)
    previous_ids = set()
    delivered = []
    for request, limit in (
        ({"action": "investigate"}, 12000),
        ({"action": "evidence", "level": "L2"}, 16000),
    ):
        control = old.query(request)
        reply = new.query(request)
        observed = exact_delivery(new, reply)
        assert observed["citation_failures"] == 0
        assert observed["bytes"] == cost(reply) <= limit
        assert len(observed["citations"]) > len(exact_delivery(old, control)["citations"])
        rows = items_from(reply)
        assert previous_ids.isdisjoint(i["id"] for i in rows)
        if not previous_ids:
            assert rows[:2] == original[:2]
        previous_ids.update(i["id"] for i in rows)
        for item in rows:
            if item["kind"] == "RTL":
                rank = item["content"]["rank"]
                delivered.append(rank)
                before = original[rank + 1]
                for field in ("citation", "rank", "traces"):
                    assert item["content"][field] == before["content"][field]
    assert delivered == list(range(1, len(delivered) + 1))
    assert delivered[-1] <= 200
    assert new.candidates == original


def test_compact_overlap_prior_and_content_hash(root):
    debug = _session(root, "E5")
    rows = debug.candidates[2:5]
    overlapping = rtl_candidates(debug.store, [{**debug.ranking[1], "end_line": 3}])[0]
    rows = [rows[0], overlapping, rows[2]]
    initial = packet(rows, "L1", evidence_mode="E5")
    assert [i["content"]["rank"] for i in initial["items"]] == [1, 2]
    sent = {item_id("RTL", initial["items"][0]["content"])}
    other = packet(
        rows[::-1], "L1", evidence_mode="E5", already=sent, prior_ranges=[("source/unit.sv", 2, 2)]
    )
    assert [i["content"]["rank"] for i in other["items"]] == [3]
    assert packet(rows[::-1], "L1", evidence_mode="E5") == initial


def test_compact_exact_budget_and_collisions(root):
    rows = _session(root, "E5").candidates[:3]
    initial = packet(rows, "L1", evidence_mode="E5")
    cap = cost(initial)
    # Account for the number of decimal digits in the budget field.
    exact = packet(rows, "L1", budget=cap, evidence_mode="E5")
    cap = cost(exact)
    assert len(packet(rows, "L1", budget=cap, evidence_mode="E5")["items"]) == 3
    assert len(packet(rows, "L1", budget=cap - 1, evidence_mode="E5")["items"]) == 2
    with pytest.raises(ValueError, match="collision"):
        packet(
            [*rows, {**rows[-1], "content": {**rows[-1]["content"], "rank": 3}}], "L1", evidence_mode="E5"
        )


def test_compact_budget_rollback_and_fallback(root):
    debug = _session(root, "E5")
    with pytest.raises(EvidenceBudgetExceeded):
        debug.query({"action": "investigate", "budget": 1024})
    assert not debug.exact_delivered and not debug.sent and debug.total_estimate == 0
    request = {
        "action": "expand",
        "method": "get_rtl_span",
        "args": {"path": "source/unit.sv", "start_line": 1, "end_line": 1},
    }
    result = debug.query(request)
    assert result["items"][0]["kind"] == "CITATION"
    assert exact_delivery(debug, result)["citation_failures"] == 0
