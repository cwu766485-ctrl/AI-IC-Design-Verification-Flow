import json
from types import SimpleNamespace

import pytest

from runtime.orchestration import public_result
from tools.axis_repair_arms import mix, select_arm
from tools.axis_repair_holdout import classify_log
from tools.ibex_prefetch_experiment import FILES, apply_edits, select_arm as select_ibex
from tools.axis_repair_pilot import apply_candidate, parse_candidates


def test_applies_edits_to_original_lines_with_exact_anchors():
    source = "module example;\n  wire valid = 0;\nendmodule\n"
    edit = {"line": 2, "old": "wire valid = 0;", "new": "wire valid = 1;"}
    assert apply_candidate(source, [edit]) == source.replace("valid = 0", "valid = 1")

    with pytest.raises(ValueError, match="anchor"):
        apply_candidate(source, [{**edit, "old": "wire ready = 0;"}])
    with pytest.raises(ValueError, match="repeated"):
        apply_candidate(source, [edit, edit])
    with pytest.raises(ValueError, match="bounded RTL line"):
        apply_candidate(source, [{**edit, "new": '$finish;'}])
    cast = {**edit, "new": "wire valid = $signed(1);"}
    assert "$signed(1)" in apply_candidate(source, [cast])


def test_candidate_budget_applies_to_model_json():
    candidates = [{"edits": [index]} for index in range(5)]
    answer = "```json\n" + json.dumps({"candidates": candidates}) + "\n```"
    assert parse_candidates(answer) == candidates[:3]


def test_public_stage_requires_final_message_and_usage():
    message = {"type": "item.completed", "item": {"type": "agent_message", "text": "handoff"}}
    usage = {"type": "turn.completed", "usage": {"input_tokens": 4, "output_tokens": 2}}
    response = SimpleNamespace(returncode=0, stdout="\n".join(map(json.dumps, [message, usage])))
    answer, receipt = public_result(response, "model", "effort")
    assert answer == "handoff"
    assert receipt["usage"] == usage["usage"]
    response.stdout = json.dumps(message)
    with pytest.raises(ValueError, match="did not complete"):
        public_result(response, "model", "effort")


def test_public_stage_rejects_completed_tool_events():
    event = {"type": "item.completed", "item": {"type": "web_search"}}
    response = SimpleNamespace(returncode=0, stdout=json.dumps(event))
    with pytest.raises(ValueError, match="unexpectedly invoked web_search"):
        public_result(response, "model", "effort")


def test_vcs_zero_exit_does_not_mask_scoreboard_failure():
    assert classify_log("Fatal:\nbyte mismatch: lanes=2\n", True) == {
        "status": "FAIL", "detail": "lanes=2"
    }
    assert classify_log("AXIS_HOLDOUT_PASS\n", False) == {"status": "BLOCKED"}


def test_mixed_arm_respects_slot_cap_and_preserves_source(tmp_path, monkeypatch):
    source = "  wire valid = 0;\n"
    edits = [{"line": 1, "old": "wire valid = 0;", "new": f"wire valid = {i};"} for i in range(1, 5)]
    rules = [("v19", edits[0:1]), ("v19", edits[1:2]), ("v19", edits[2:3])]
    llm = [("llm", edits[0:1]), ("llm", edits[3:4])]
    monkeypatch.setattr("tools.axis_repair_arms.evaluate",
                        lambda *args: {"oracle_pass": True})

    result = select_arm(tmp_path, source, tmp_path / "mixed", mix(rules, llm), "iverilog")
    assert [candidate["origin"] for candidate in result["attempts"]] == ["v19", "v19", "llm"]
    assert result["duplicates"][0]["origin"] == "llm"
    assert result["selected"]["slot"] == 1
    assert (tmp_path / "mixed" / "frozen_axis_adapter.v").read_text() == "  wire valid = 1;\n"


def test_ibex_edits_are_bound_to_independent_file_anchors():
    sources = {"prefetch.sv": "wire ready = 0;\n", "fifo.sv": "wire full = 0;\n"}
    edits = [
        {"file": "prefetch.sv", "line": 1, "old": "wire ready = 0;", "new": "wire ready = 1;"},
        {"file": "fifo.sv", "line": 1, "old": "wire full = 0;", "new": "wire full = 1;"},
    ]
    assert apply_edits(sources, edits) == {
        "prefetch.sv": "wire ready = 1;\n", "fifo.sv": "wire full = 1;\n"
    }
    with pytest.raises(ValueError, match="outside public RTL scope"):
        apply_edits(sources, [{**edits[0], "file": "bench.sv"}])


def test_ibex_checker_rejects_before_public_probe_and_accounts_for_budget(tmp_path, monkeypatch):
    sources = {name: "wire flag = 0;\n" for name in FILES}
    proposals = [("llm", [{"file": FILES[0], "line": 1, "old": "wire flag = 0;",
                           "new": f"wire flag = {value};"}]) for value in (1, 2, 3)]
    public_variants = []

    def public_probe(_case, variant, _folder):
        public_variants.append(variant[FILES[0]])
        return {"status": "PASS"}

    def checker(variant, _folder, _digest):
        return {"decision": "REJECT" if variant[FILES[0]].endswith("1;\n") else "RETAIN_WITH_RISK",
                "simulations": 1}

    monkeypatch.setattr("tools.ibex_prefetch_experiment.public_probe", public_probe)
    result = select_ibex(tmp_path, sources, tmp_path / "selection", proposals,
                         checker=checker, probe_budget=3)
    assert result["attempts"][0]["rejected"] == "HARDWARE_CONTRACT"
    assert result["attempts"][1]["semantic_checker"]["decision"] == "RETAIN_WITH_RISK"
    assert result["selected"]["slot"] == 2
    assert public_variants == ["wire flag = 2;\n"]
    assert result["budget_limited"]


def test_compact_planner_receives_original_anchors_and_structured_evidence():
    from tools.v23_baseline import compact_plan_input

    prompt = compact_plan_input("public issue", {"a.sv": "module a;\nendmodule\n"},
                                {"first_mismatch_cycle": 5})
    payload = json.loads(prompt.splitlines()[-1])
    assert payload["public_issue"] == "public issue"
    assert payload["line_numbered_RTL"]["a.sv"] == "1: module a;\n2: endmodule"
    assert payload["public_evidence"]["first_mismatch_cycle"] == 5


def test_dual_model_ledger_charges_cached_input_once_and_reserves_remainder():
    from tools.v23_baseline import LIMIT, remaining_budget

    planner = {"input_tokens": 260_882, "cached_input_tokens": 229_642,
               "output_tokens": 5_381, "tool_calls": 11}
    budget = remaining_budget([planner])
    assert budget.tokens == 83_737
    assert budget.tool_calls == 39
    assert remaining_budget([{**planner, "input_tokens": LIMIT.tokens}]) is None
