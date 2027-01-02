import json
import shutil
from pathlib import Path

import pytest

from runtime.fifo_plan import build_plan, load_json, sha256
from runtime.fifo_public import repair
from runtime.fifo_score import score
from runtime.fifo_sim import check_candidate
from tools.fifo_cost import EXAMPLE, cohort, study

pytest.importorskip("pyslang")

SPEC = load_json(EXAMPLE / "contract.json")
RTL = (EXAMPLE / "fifo.sv").read_bytes().decode()
CASES = cohort(RTL)
USAGE = {"usage": {"input_tokens": 100, "output_tokens": 50}}
IVERILOG = pytest.mark.skipif(
    not shutil.which("iverilog") or not shutil.which("vvp"), reason="Icarus unavailable"
)


@IVERILOG
def test_reference_simulation(tmp_path):
    root = tmp_path / "public"
    result = check_candidate(SPEC, RTL, root)
    assert result["passed"]
    assert result["compile"]["status"] == result["simulation"]["execution_status"] == "passed"
    assert result["simulation"]["cycles"] == 46
    assert {row["rule_id"] for row in result["simulation"]["findings"]} == {
        "FIFO.ACCOUNTING", "RESET.INITIALIZATION"
    }
    assert len(result["coverage"]["covered"]) == 18
    assert result["coverage"]["missing"] == []
    for field, path in (("rtl", "dut.sv"), ("plan", "plan.json"), ("bench", "tb.sv"),
                        ("observations", "observations.json")):
        assert result[field + "_sha256"] == sha256((root / path).read_bytes())
    plan = load_json(root / "plan.json")
    assert plan["public_contract_sha256"] == result["contract_sha256"]
    assert plan["rtl_sha256"] == result["rtl_sha256"]


@IVERILOG
@pytest.mark.parametrize("case", [name for name in CASES if name != "reference"])
def test_behavioral_controls(case, tmp_path):
    result = check_candidate(SPEC, CASES[case], tmp_path / case)
    assert result["elaboration"]["status"] == result["compile"]["status"] == "passed"
    assert result["simulation"]["execution_status"] == "passed"
    assert result["simulation"]["status"] == "failed"
    assert result["simulation"]["failures"][0]["expected"] is not None
    assert result["coverage"]["status"] == "failed"
    assert not result["passed"]


@pytest.mark.parametrize(("spec", "rtl", "reason"), [
    (SPEC | {"depth": 4}, RTL, "storage"),
    (SPEC | {"width": 9}, RTL, "data_in"),
    (SPEC | {"ports": SPEC["ports"] | {"push": "unbound"}}, RTL, "ports"),
    (SPEC | {"ports": SPEC["ports"] | {"push": "pop"}}, RTL, "duplicate"),
    (SPEC | {"ports": SPEC["ports"] | {"clock": "rst", "reset": "clk"}}, RTL, "clock"),
    (SPEC | {"taps": {"wr_ptr": "absent"}}, RTL, "tap"),
    (SPEC | {"taps": {"wr_ptr": "storage"}}, RTL, "duplicate"),
    (SPEC | {"empty_policy": "heuristic"}, RTL, "empty_policy"),
    (SPEC, RTL.replace("posedge clk", "negedge clk"), "rising edge"),
    (SPEC, RTL.replace("posedge clk", "posedge clk or posedge rst"), "rising edge"),
    (SPEC, RTL.replace("if (rst)", "if (!rst)"), "active-high"),
    (SPEC, RTL.replace("if (rst)", "if (push)"), "active-high"),
    (SPEC, RTL.replace("assign full =", "assign full = )"), "syntax"),
])
def test_elaboration_rejects_unbound_or_unsupported(spec, rtl, reason, tmp_path):
    result = check_candidate(spec, rtl, tmp_path / "public")
    if reason == "syntax":
        assert result["elaboration"]["errors"]
        assert result["elaboration"]["status"] == "failed"
    else:
        assert result["elaboration"]["status"] == "unsupported"
        assert reason in result["elaboration"]["reason"]
    assert result["compile"]["status"] == result["simulation"]["status"] == "unrun"
    assert result["coverage"]["status"] == "unrun"


@IVERILOG
def test_alternate_priorities_optional_taps_and_named_ports(tmp_path):
    rtl = CASES["full_priority"].replace("pop && (!empty || push)", "pop && !empty")
    spec = SPEC | {"full_policy": "pop-only", "empty_policy": "leave-one", "taps": {}}
    rtl = rtl.replace("full, empty", "empty, full")
    result = check_candidate(spec, rtl, tmp_path / "alternate")
    assert result["passed"]
    assert result["elaboration"]["bindings"]["undeclared_taps"] == ["wr_ptr", "rd_ptr", "occupancy"]
    assert "full-priority/pop-only" in result["coverage"]["covered"]
    assert "empty-priority/leave-one" in result["coverage"]["covered"]


def test_plan_repeats_and_covers_required_pairs():
    compact = build_plan(SPEC, "compact")
    assert compact == build_plan(SPEC, "compact")
    isolated = build_plan(SPEC, "isolated")
    assert compact["coverage_obligations"].keys() == isolated["coverage_obligations"].keys()
    assert len(compact["cycles"]) < len(isolated["cycles"])
    for state in ("empty", "middle", "full"):
        for pair in ("00", "01", "10", "11"):
            first, _ = compact["coverage_obligations"][f"cross/{state}/{pair}"]
            row = compact["cycles"][first]
            assert f"{row['push']}{row['pop']}" == pair
            expected = row["expected"]
            assert state == ("empty" if expected["empty"] else "full" if expected["full"] else "middle")


@IVERILOG
def test_failed_observation_retry_freeze_and_separate_evaluation(tmp_path):
    root = tmp_path / "repair"
    evaluator_root = tmp_path / "independent-only-token"
    evaluator_bench = Path(__file__).with_name("fixtures") / "fifo_independent.sv"
    calls = []

    def model(prompt):
        calls.append(prompt)
        packet = json.loads(prompt)
        assert set(packet) == {"task", "contract", "rtl", "observation", "remaining_reported_token_budget"}
        assert packet["contract"] == SPEC and packet["rtl"] == CASES["payload"]
        assert packet["observation"]["simulation"]["failures"][0]["signal"] == "data_out"
        assert packet["observation"]["plan_sha256"]
        assert str(root) not in prompt and str(evaluator_root) not in prompt
        assert evaluator_bench.name not in prompt and "AIC_FIFO_EVAL_PASS" not in prompt
        return RTL, USAGE

    result = repair(SPEC, CASES["payload"], root, model=model)
    assert result["status"] == "frozen"
    assert [entry["passed"] for entry in result["attempts"]] == [False, True]
    assert len(calls) == result["model_calls"] == 1
    assert result["input_tokens"] == 100 and result["output_tokens"] == 50
    assert not evaluator_root.exists()
    path = root / "frozen.json"
    frozen_bytes = path.read_bytes()
    frozen = load_json(path)
    outcome = score(frozen, evaluator_bench.read_bytes(), evaluator_root)
    assert outcome["passed"] and outcome["freeze_sha256"] == result["freeze_sha256"]
    failed = score(frozen, evaluator_bench.read_bytes().replace(b"AIC_FIFO_EVAL_PASS", b"other"),
                   tmp_path / "no-pass-marker")
    assert not failed["passed"]
    assert path.read_bytes() == frozen_bytes and len(calls) == 1
    with pytest.raises(ValueError, match="hash mismatch"):
        score(frozen | {"rtl": CASES["wrap"]}, evaluator_bench.read_bytes(), tmp_path / "tampered")
    with pytest.raises(ValueError, match="public pass required"):
        score(frozen | {"public_evidence": []}, evaluator_bench.read_bytes(), tmp_path / "malformed")


@IVERILOG
@pytest.mark.parametrize(("budget", "statuses", "count"), [
    (149, "token_budget_exhausted", 1),
    (150, "token_budget_exhausted", 2),
    (300, "attempt_budget_exhausted", 3),
])
def test_budget_exhaustion_never_freezes(tmp_path, budget, statuses, count):
    root = tmp_path / "repair"
    result = repair(SPEC, CASES["wrap"], root, model=lambda _: (CASES["wrap"], USAGE),
                    max_model_calls=2, token_budget=budget)
    assert result["status"] == statuses and len(result["attempts"]) == count
    assert result["freeze_sha256"] is None and not (root / "frozen.json").exists()


@IVERILOG
def test_public_pass_with_zero_calls_freezes(tmp_path):
    def unexpected(_):
        pytest.fail("public pass must skip model and evaluation")

    root = tmp_path / "repair"
    result = repair(SPEC, RTL, root, model=unexpected, max_model_calls=0)
    assert result["status"] == "frozen" and result["model_calls"] == 0
    assert (root / "frozen.json").exists()


def test_tool_unavailable_blocks_repair(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))

    def unexpected(_):
        pytest.fail("missing tool is not candidate feedback")

    result = repair(SPEC, RTL, tmp_path / "repair", model=unexpected)
    assert result["status"] == "tool_blocked" and result["model_calls"] == 0
    assert result["attempts"][0]["compile"]["status"] == "unavailable"


@IVERILOG
def test_cost_study_preserves_obligations_and_controls(tmp_path):
    report = study(tmp_path / "study", "iverilog")
    assert report["comparable"]
    assert report["totals"]["compact"]["cycles"] < report["totals"]["isolated"]["cycles"]
    for totals in report["totals"].values():
        assert totals["compiler_launches"] == totals["simulator_launches"] == len(CASES)
        assert totals["input_tokens"] == totals["output_tokens"] == 0


@IVERILOG
def test_frozen_development_corpus_preserves_all_verdicts(tmp_path):
    report = study(tmp_path / "study", "iverilog", corpus_path=EXAMPLE / "study-corpus.json")
    assert report["comparable"]
    for results in report["arms"].values():
        assert sum(row["passed"] for row in results.values()) == 1
        assert sum(row["caught"] for row in results.values()) == 9
        assert all(len(row["obligations"]) == 18 for row in results.values())


@IVERILOG
def test_public_cache_revalidates_and_ignores_corrupted_entries(tmp_path):
    from runtime.fifo_cache import cached_check, identity

    if identity(SPEC, RTL, "compact") is None:
        pytest.skip("unrecognized Icarus installation layout")
    cache = tmp_path / "cache"
    cold = cached_check(SPEC, RTL, tmp_path / "cold", cache)
    warm = cached_check(SPEC, RTL, tmp_path / "warm", cache)
    assert cold["cache"]["status"] == "MISS"
    assert warm["cache"]["status"] == "HIT"
    assert warm["passed"] is cold["passed"] is True
    assert warm["observations_sha256"] == cold["observations_sha256"]
    assert not warm["simulation"]["launched"] and not warm["compile"]["launched"]

    changed = cached_check(SPEC, RTL + "\n", tmp_path / "source-change", cache)
    other = cached_check(SPEC, RTL, tmp_path / "strategy-change", cache, strategy="isolated")
    assert changed["cache"]["key"] != cold["cache"]["key"] != other["cache"]["key"]
    (cache / warm["cache"]["key"] / "observations.json").write_text("{}")
    recovered = cached_check(SPEC, RTL, tmp_path / "recovered", cache)
    assert recovered["cache"]["status"] == "MISS"
    assert recovered["simulation"]["launched"] and recovered["passed"]
