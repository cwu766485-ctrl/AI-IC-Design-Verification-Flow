"""Public synthetic inputs only. No EDA runs or model credentials."""
from copy import deepcopy
from hashlib import sha256

import pytest

from runtime.evidence.context_budget import cost
from runtime.evidence.evidence_store import EvidenceStore
from runtime.hardware_debug import EvidenceBudgetExceeded, HardwareDebug
from tools.efficient.brief import View, fingerprints
from tools.final_trial.view import make_view


@pytest.fixture
def base(tmp_path):
    files = {
        "source/unit.sv": "".join(f"wire signal_{n}; // fixed synthetic fixture\n" for n in range(1, 201)),
        "failure.log": "bad result\nsecond report\n",
        "design_spec.md": "".join(f"public rule {n}\n" for n in range(1, 13)),
    }
    (tmp_path / "source").mkdir()
    for path, text in files.items():
        (tmp_path / path).write_text(text)
    debug = HardwareDebug.__new__(HardwareDebug)
    debug.root = tmp_path
    debug.store = EvidenceStore(tmp_path)
    debug.challenge = {"challenge_id": "example", "inputs": {
        path: sha256(text.encode()).hexdigest() for path, text in files.items()}}
    debug.failure = {"event_id": debug.store.add_span("failure.log", 1, 1), "time_ns": 40}
    debug.init_delivery_state()
    ranked = [{"id": debug.store.add_span("source/unit.sv", start, start + 1),
               "kind": "RTL", "content": {"rank": rank}}
              for rank, start in enumerate([16, 18, 30, 40, 50], 1)]
    observation = {"event_id": debug.failure["event_id"],
                   "evidence_id": debug.store.add_span("design_spec.md", 3, 3),
                   "basis": "public obligation", "signal": "example.grant", "trace_time_fs": 50}
    ranked[0]["content"]["traces"] = {"write": observation, "z_other": observation}
    debug.ranking = [item["content"] for item in ranked]
    return View(debug, {"packet": {"items": [
        {"kind": "FAILURE", "id": debug.store.add_span("failure.log", 2, 2)}, *ranked]}})


def test_delivery_is_shorter_exact_and_stable(base):
    old = deepcopy(base).query({"action": "brief"})
    frozen = fingerprints(base)
    view = make_view(base)
    brief = view.query({"action": "brief"})
    assert view.first is base.first and view.aliases is base.aliases and view.debug is base.debug
    assert fingerprints(view) == frozen and cost(brief) < cost(old)
    assert "second report" not in brief["text"] and "public rule 9" not in brief["text"]
    assert "E3 hypothesis #1 | write grant @50fs (public obligation) source/unit.sv:16-17" in brief["text"]
    assert "z_other" not in brief["text"] and "hypothesis #2 " not in brief["text"]
    assert "hypothesis #3 " in brief["text"] and "hypothesis #4 " not in brief["text"]
    assert "context before #1 source/unit.sv:11-15" in brief["text"]
    assert "context after #1 source/unit.sv:18-22" in brief["text"]
    assert view.debug.exact_delivered == set(view.aliases.values())
    assert view.query({"action": "brief"}) == brief
    assert len(view.debug.exact_ranges) == len(view.aliases)
    assert view.debug.total_estimate == 2 * cost(brief)


def test_c_is_identical_prefix_without_hardware(base):
    hardware = make_view(deepcopy(base)).query({"action": "brief"})
    base.debug.ranking = []
    view = make_view(base)
    basic = view.query({"action": "brief"})
    assert hardware["text"].startswith(basic["text"])
    assert "first public failure" in basic["text"] and "public spec" in basic["text"]
    assert "source/" not in basic["text"] and "hypothesis" not in basic["text"]
    assert set(view.aliases) == {"E1", "E2"}


@pytest.mark.parametrize("change", [
    {"uncertain": True}, {"event_id": "other"}, {"trace_time_fs": "UNKNOWN"},
    {"evidence_id": "missing"}, {"basis": "guess"},
])
def test_unbound_trace_suppressed(base, change):
    base.debug.ranking[0]["traces"]["write"].update(change)
    text = make_view(base).query({"action": "brief"})["text"]
    assert "hypothesis #1 source/unit.sv:16-17" in text
    assert "grant" not in text


def test_materialization_requires_actual_delivery(base):
    view = make_view(base)
    view.query({"action": "brief"})
    details = dict(first_failure_cycle="UNKNOWN", failure_time="UNKNOWN", root_cause="cause",
                   causal_propagation=["state"], related_signals=["s"], proposed_fix="fix",
                   confidence=.5, evidence_ids=["E1", "E3"])
    report = {"challenge_id": "example", "diagnosis_details": details}
    citations = view.materialize(report)["diagnosis_details"]["supporting_evidence"]
    assert [(c["start_line"], c["end_line"]) for c in citations] == [(1, 1), (16, 17)]
    details["evidence_ids"] = [base.first["packet"]["items"][-1]["id"]]
    with pytest.raises(ValueError):
        view.materialize(report)


def test_batched_cite_paginates_and_preserves_receipts(base):
    view = make_view(base)
    view.query({"action": "brief"})
    aliases = dict(view.aliases)
    ranges = [{"path": "source/unit.sv", "start_line": 1, "end_line": 1},
              {"path": "source/unit.sv", "start_line": 81, "end_line": 999}]
    page = view.query({"action": "cite", "ranges": ranges, "limit": 600})
    assert cost(page) <= 600 and "NEXT ./aicflow lines" in page["text"]
    assert "EOF source/unit.sv:200" in page["text"] and "1: wire signal_1;" in page["text"]
    assert aliases.items() <= view.aliases.items()
    rest = page["next_ranges"]
    assert rest[0]["start_line"] == view.debug.exact_ranges[-1][2] + 1
    assert rest[0]["end_line"] == 200
    assert view.debug.exact_delivered == set(view.aliases.values())


def test_initial_transaction_rolls_back_on_limit_or_seal_mismatch(base):
    view = make_view(base)
    refs = dict(view.debug.store.references)
    view.debug.max_total_estimate = 10
    with pytest.raises(EvidenceBudgetExceeded):
        view.query({"action": "brief"})
    view.debug.max_total_estimate = None
    (view.debug.root / "source/unit.sv").write_text("tampered")
    with pytest.raises(ValueError, match="seal"):
        view.query({"action": "brief"})
    assert not view.aliases and not view.debug.exact_ranges and not view.debug.sent
    assert view.debug.store.references == refs and view.debug.total_estimate == 0
    assert view.debug.query_count == 0
