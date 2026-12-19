"""Small public fixtures only. No real dispatch or EDA invocations."""
from hashlib import sha256

import pytest

from runtime.evidence.evidence_store import EvidenceStore
from runtime.hardware_debug import EvidenceBudgetExceeded, HardwareDebug
from tools.efficient.brief import View
from tools.efficient.launch import Gateway, Pending
from tools.efficient.trial import RESERVES, required, verify_probe


@pytest.fixture
def view(tmp_path):
    (tmp_path / "source").mkdir()
    (tmp_path / "source/d.sv").write_text("first\nkeep\nfinal")
    (tmp_path / "failure.log").write_text("failure at time 8")
    (tmp_path / "secret").write_text("private")
    files = {"source/d.sv": "", "failure.log": ""}
    debug = HardwareDebug.__new__(HardwareDebug)
    debug.root = tmp_path
    debug.challenge = {"inputs": files, "challenge_id": "fixture"}
    debug.store = EvidenceStore(tmp_path)
    debug.failure = {"event_id": debug.store.add_span("failure.log", 1, 1)}
    debug.init_delivery_state()
    rtl = debug.store.add_span("source/d.sv", 2, 2)
    return View(debug, {"items": [{"id": rtl, "kind": "RTL", "content": {"rank": 1}}]})


def test_exact_rank_and_separate_context(view):
    text = view.query({"action": "brief"})["text"]
    assert "E2 hypothesis #1 source/d.sv:2-2" in text
    assert "E3 context before #1" in text and "E4 context after #1" in text
    assert view.debug.store.resolve(view.aliases["E2"])["excerpt"] == "keep"
    report = {"challenge_id": "fixture", "diagnosis_details": dict(
        first_failure_cycle="UNKNOWN", failure_time="UNKNOWN", root_cause="cause",
        causal_propagation=["state"], related_signals=["s"], proposed_fix="fix",
        confidence=.5, evidence_ids=["E1","E2"])}
    resolved = view.materialize(report)["diagnosis_details"]["supporting_evidence"]
    assert [r["excerpt"] for r in resolved] == ["failure at time 8", "keep"]
    report["diagnosis_details"]["evidence_ids"] = ["E99"]
    with pytest.raises(ValueError):
        view.materialize(report)


def test_no_control_ranking(view):
    view.first = {"items":[]}
    assert "hypothesis" not in view.query({"action":"brief"})["text"]
    assert len(view.aliases) == 1


def test_transactional_budget_and_late_error(view):
    request = {"action": "cite", "ranges": [{"path":"source/d.sv","start_line":1,"end_line":2}]}
    with pytest.raises(EvidenceBudgetExceeded):
        view.query({**request,"limit":10})
    with pytest.raises(ValueError):
        view.query({**request, "ranges": request["ranges"]+[{"path":"secret","start_line":1,"end_line":1}]})
    assert not view.aliases and not view.debug.delivered and not view.debug.total_estimate
    assert "E1" in view.query(request)["text"]
    view.debug.max_total_estimate = view.debug.total_estimate
    with pytest.raises(EvidenceBudgetExceeded):
        view.query({"action":"brief"})
    assert len(view.aliases)==1


def test_pending_rejects_drift(view, tmp_path, monkeypatch):
    from tools.efficient import launch
    view.debug.ranking = []
    monkeypatch.setattr(launch, "build", lambda *args:view)
    pending = Pending(None, {}, tmp_path, "basic", {"ranking_sha256":"changed"}, 12000)
    with pytest.raises(ValueError, match="frozen"):
        pending.query({"action":"brief"})


def test_validation_does_not_cover_a_different_diff(tmp_path):
    gateway = Gateway.__new__(Gateway)
    gateway.workspace = tmp_path
    (tmp_path / "output").mkdir()
    path = tmp_path / "output/candidate.diff"
    path.write_bytes(b"original")
    gateway.validated = sha256(path.read_bytes()).hexdigest()
    gateway.submitting = True
    assert gateway.read_output("candidate.diff", 100) == b"original"
    path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        gateway.read_output("candidate.diff", 100)


def test_grant_is_separate_and_preflight_bound(tmp_path):
    file = tmp_path / "preflight"
    file.write_text("test")
    grant = required(tmp_path, file, "sha")
    assert grant["max_attempts"] == 6 and grant["stop_on_failed_pair"]
    assert 2*sum(RESERVES.values()) == grant["soft_total_tokens"] == 9489284
    assert grant["tasks"] == ["task03","task02","task06"]
    file.write_text("changed")
    assert required(tmp_path, file, "sha") != grant
    with pytest.raises(ValueError):
        verify_probe({"registration":"other"}, [], {}, None, "sha")
