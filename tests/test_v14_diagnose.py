"""Protocol, unknown handling, and independent HDL controls."""
import itertools
import json
import shutil

import pytest

from tools.v12.transfer.simulate import run_sv
from tools.v14.diagnose import (
    CONFIG, HERE, _cite, _render, _signature, memory_first, memory_trace, parse_run,
)
from tools.v14.diagnostic_select import plan, retain, separation


@pytest.mark.parametrize("values,expected", [
    ([], 0), (["UNKNOWN", "a"], 0), (["a", "b", "UNKNOWN"], 2/9),
    (["PASS", "PASS", "a", "b"], 10/16), (["a", "a"], 0),
])
def test_distinguishable_pairs(values, expected):
    assert separation(values) == expected


def test_unknown_or_untrusted_request():
    assert plan({})["status"] == "UNKNOWN"
    assert plan({"contract": True, "actions": []})["status"] == "UNKNOWN"
    assert plan({"contract": False, "actions": [1, 2]})["status"] == "UNKNOWN"
    assert retain(["PASS", "x"], "UNKNOWN") == [0, 1]
    assert retain(["UNKNOWN", "x"], "y") == [0]
    assert retain(["PASS", "x"], "y") == []


def test_selection_tie_cost_and_divergence():
    input_data = dict(contract=True, seed=1405, policies=["detect", "distinguish"], actions=[
        {"cost": [4, 1], "predictions": ["a", "a", "a"]},
        {"cost": [4, 2], "predictions": ["a", "b", "PASS"]},
        {"cost": [4, 1], "predictions": ["b", "c", "PASS"]},
    ])
    chosen = plan(input_data)["policies"]
    assert chosen["detect"]["first"] == 0
    assert chosen["distinguish"]["first"] == 2
    assert plan(input_data)["policies"] == chosen


@pytest.mark.parametrize("ok,legal,text", [
    (False, True, "FAIL 0 valid"), (True, False, "FAIL 1 ready"), (True, True, "UNKNOWN"),
    (True, True, ""), (True, True, "FAIL 2 valid"), (True, True, "FAIL 0 data\nUNKNOWN"),
    (True, True, "FAIL 0 valid\nPASS"),
])
def test_no_kill_for_invalid_run(ok, legal, text):
    assert parse_run(dict(ok=ok, stdout=text), 2, legal) == "UNKNOWN"


def test_independent_memory_contract():
    assert [(v, d) for *_, v, d in memory_trace("A0R0")] == [
        (0, 0), (0, 0), (1, 23), (0, 0), (1, 0), (0, 0)]
    assert memory_trace("C0")[2][-2:] == (1, 0)
    assert memory_trace("AB01")[3][-2:] == (1, 23)
    assert memory_trace("AB01")[4][-2:] == (1, 64)
    with pytest.raises(ValueError):
        memory_trace("?")
    spec = json.loads(CONFIG.read_text())["protocols"]["memory"]
    for pattern in itertools.product(spec["actions"], repeat=spec["slots"]):
        assert memory_first(memory_trace(pattern), 0) is None


@pytest.mark.parametrize("bug,pattern", [
    (0, "AB01"), (1, "A0"), (2, "B1"), (3, "0"), (4, "1-"), (5, "0"),
    (6, "A0"), (7, "AR0"), (8, "C0"), (9, "0")
])
def test_hdl_control(tmp_path, bug, pattern):
    if not (shutil.which("iverilog") and shutil.which("vvp")):
        pytest.skip("Icarus not installed")
    trace = memory_trace(pattern)
    design = f"`define MUT {bug}\n" + (HERE / "diagnostic_memory.sv").read_text()
    bench = _render(None, "memory", trace)
    result = run_sv(design, bench, tmp_path)
    assert result["ok"]
    obs = parse_run(result, len(trace), True)
    assert obs == ("UNKNOWN" if bug == 9 else _signature(memory_first(trace, bug)))
    if 0 < bug < 9:
        assert obs.startswith("FAIL ")
        prefix = trace[:int(obs.split()[1])+1]
        evidence = _cite(_render(None, "memory", prefix), obs, prefix)
        assert [ref["role"] for ref in evidence] == ["stimulus", "guard"]


def test_conflicting_reproduction_cannot_remove_hypothesis(monkeypatch, tmp_path):
    from tools.v14 import diagnose

    outcomes = iter(["FAIL 0 valid", "PASS", "PASS"])

    def fake_sv(design, bench, directory):
        directory.mkdir(parents=True)
        (directory / "design.vvp").touch()
        return {"ok": True, "stdout": next(outcomes), "error": ""}

    monkeypatch.setattr(diagnose, "run_sv", fake_sv)
    row = diagnose._case(None, "memory", "", "development", 1, "common",
                         {"first": 0, "next": {"UNKNOWN": 1}},
                         [{"predictions": ["PASS", "FAIL 0 valid"]}, {"predictions": ["PASS", "PASS"]}],
                         [memory_trace("-"), memory_trace("0")], tmp_path)
    assert row["compatible"] == 2 and row["conflicts"] == 1 and row["detected"] == 0
    assert row["first_correct_query"] is None and row["verified"] is False
    event = json.loads((tmp_path / "observations.json").read_text())[0]
    assert event["status"] == "CONFLICT" and event["unresolved"]


def test_audit_rejects_changed_guard(tmp_path):
    from tools.v14.diagnostic_verify import _prefix

    trace = memory_trace("0")
    prefix = trace[:2]
    obs = "FAIL 1 data"
    replay = tmp_path / "replay"
    replay.mkdir()
    for folder, stimulus in ((tmp_path, trace), (replay, prefix)):
        (folder / "design.sv").write_text("same fixture")
        (folder / "bench.sv").write_text(_render(None, "memory", stimulus))
    (replay / "design.vvp").touch()
    (replay / "simulate.stdout").write_text(obs)
    refs = _cite(_render(None, "memory", prefix), obs, prefix)
    entry = {"observation": obs, "replay": obs, "prefix": prefix, "citations": refs}
    evidence = replay / "evidence.json"
    evidence.write_text(json.dumps(entry))
    assert _prefix(replay, obs, {"citations_per_trigger": 2}) == 2
    refs[-1]["line"] -= 1
    evidence.write_text(json.dumps(entry))
    with pytest.raises(ValueError, match="citation"):
        _prefix(replay, obs, {"citations_per_trigger": 2})
