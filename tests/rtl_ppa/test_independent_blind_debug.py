import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills/rtl-ppa-optimization/scripts"
sys.path.insert(0, str(SCRIPTS))
import independent_blind_debug as bench
from blind_debug_benchmark import BenchmarkInputError, score_response, write_answer_key


@pytest.mark.parametrize("code,log,markers,uvm,expected", [
    (0, "PASS\nUVM_ERROR : 0\nUVM_FATAL : 0\n", ["PASS"], True, "PASS"),
    (0, "PASS\nUVM_ERROR : 1\nUVM_FATAL : 0\n", ["PASS"], True, "FAIL"),
    (0, "PASS\nUVM_FATAL tb.sv(6) timeout\nUVM_ERROR : 0\nUVM_FATAL : 0", ["PASS"], True, "FAIL"),
    (0, "PASS\nFatal: tb.sv", ["PASS"], False, "FAIL"),
    (0, "PASS\nError-[ABC] bad compile", ["PASS"], False, "FAIL"),
    (0, "PASS\nAssertion xyz failed", ["PASS"], False, "FAIL"),
    (0, "PASS\nUVM_ERROR : 0", ["PASS"], True, "FAIL"),
    (1, "PASS", ["PASS"], False, "FAIL"),
    (0, "", ["PASS"], False, "FAIL"),
])
def test_false_success(code, log, markers, uvm, expected):
    assert bench.outcome(code, log, markers, uvm=uvm) == expected


def test_negative_control_requires_exact_expected_diagnostic():
    text = "UVM_ERROR tb [INJECTED]\nPASS\nUVM_ERROR : 0\nUVM_FATAL : 0"
    expected = [r"^UVM_ERROR tb \[INJECTED\]$"]
    assert bench.outcome(0, text, ["PASS"], uvm=True, expected_diagnostics=expected) == "PASS"
    assert bench.outcome(0, text + "\nUVM_ERROR tb [OTHER]", ["PASS"],
                         uvm=True, expected_diagnostics=expected) == "FAIL"
    assert bench.outcome(0, text.replace("INJECTED", "OTHER"), ["PASS"],
                         uvm=True, expected_diagnostics=expected) == "FAIL"


def config(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "dut.sv").write_text("module dut; wire x=0; endmodule\n")
    (source / "tb.sv").write_text("module tb; endmodule\n")
    spec = tmp_path / "spec.md"
    spec.write_text("x must be high")
    stages = [
        {"name": "compile", "kind": "compile", "argv": [sys.executable, "-c", "print('BUILD')"],
         "required": ["BUILD"]},
        {"name": "original", "kind": "failed_seed", "argv": [
            sys.executable, "-c",
            "from pathlib import Path; print('PASS' if 'x=1' in Path('dut.sv').read_text() else 'Fatal: x low')"],
         "required": ["PASS"]},
    ]
    for kind in ("directed", "hidden_random", "mandatory"):
        stages.append({"name": kind, "kind": kind, "argv": [sys.executable, "-c", f"print('PASS {kind}')"],
                       "required": [f"PASS {kind}"]})
    cfg = {"source": str(source), "files": ["dut.sv", "tb.sv"], "spec": str(spec),
           "challenge_id": "neutral", "seed": 1, "stages": stages,
           "failure_signature": "x low", "patchable_rtl": ["dut.sv"],
           "leakage_review": "PASS", "model": "mock", "budget": {"tokens": 100}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    return cfg, path


def test_prepare_isolation_and_hashes(tmp_path):
    cfg, path = config(tmp_path)
    (Path(cfg["source"]) / "answer.json").write_text("private key")
    root = tmp_path / "trial"
    assert bench.prepare(path, root)["status"] == "PASS"
    packet = root / "packet"
    assert not any("answer" in f for f in bench.inventory(packet))
    assert not (packet / "source/dut.sv").stat().st_mode & 0o222
    assert bench.handoff(path, root, tmp_path / "export", "A")["status"] == "BLOCKED"
    assert not (tmp_path / "export/evaluator").exists()
    assert bench.inventory(tmp_path / "export/input") == bench.inventory(packet)
    (packet / "source/dut.sv").chmod(0o600)
    (packet / "source/dut.sv").write_text("changed")
    with pytest.raises(BenchmarkInputError, match="changed"):
        bench.handoff(path, root, tmp_path / "another", "A")


def test_reject_answer_path_and_symlink(tmp_path):
    cfg, path = config(tmp_path)
    source = Path(cfg["source"])
    (source / "answer.sv").write_text("secret")
    cfg["files"].append("answer.sv")
    path.write_text(json.dumps(cfg))
    with pytest.raises(BenchmarkInputError, match="answer-bearing"):
        bench.prepare(path, tmp_path / "trial")
    (source / "escape.sv").symlink_to(path)
    with pytest.raises(BenchmarkInputError, match="unsafe"):
        bench.copy_snapshot(source, tmp_path / "copy", ["escape.sv"])


def test_curator_forbidden_content(tmp_path):
    cfg, path = config(tmp_path)
    cfg["forbidden_fragments"] = ["x must be high"]
    path.write_text(json.dumps(cfg))
    with pytest.raises(BenchmarkInputError, match="answer material"):
        bench.prepare(path, tmp_path / "trial")


def test_freeze_and_validate_mock(tmp_path):
    cfg, path = config(tmp_path)
    root = tmp_path / "trial"
    bench.prepare(path, root)
    bench.handoff(path, root, tmp_path / "export", "A")
    response = tmp_path / "response"
    response.mkdir()
    expected = {"root_cause_class": "logic", "primary_module": "dut", "primary_signal": "x",
                "causal_facts": ["constant low"], "patch_invariants": ["interface"],
                "revalidation_stages": ["directed", "regression"]}
    (response / "diagnosis.json").write_text(json.dumps(
        {"schema_version": 1, "challenge_id": "neutral", **expected}))
    (response / "candidate.diff").write_text(
        "--- a/dut.sv\n+++ b/dut.sv\n@@ -1 +1 @@\n"
        "-module dut; wire x=0; endmodule\n+module dut; wire x=1; endmodule\n")
    attestation = tmp_path / "attestation.json"
    attestation.write_text(json.dumps({
        "isolation_review": "PASS", "challenge_id": "neutral", "arm": "A",
        "session_id": "mock", "model": "mock", "budget": cfg["budget"],
        "handoff_sha256": bench.sha(root / "evaluator/A-handoff.json")}))
    bench.freeze(path, root, response, "A", attestation)
    key = tmp_path / "key.json"
    write_answer_key(key, "neutral", expected)
    frozen = bench.frozen_response(root, "A")
    assert score_response(key, frozen / "diagnosis.json")["exact_match"]
    # Changes in the original response after freeze cannot influence scoring.
    (response / "diagnosis.json").write_text("{}")
    assert score_response(key, frozen / "diagnosis.json")["exact_match"]
    report = bench.validate(path, root, "A")
    assert report["status"] == "PASS"
    assert report["patch_correctness"] == "NOT_RUN"
    assert report["telemetry"]["evaluation_simulation_count"] == 4
    assert report["telemetry"]["input_tokens"] == "UNKNOWN"


def test_integrity_rejects_checker_and_assertion_edits(tmp_path):
    before = tmp_path / "before"
    after = tmp_path / "after"
    for root in (before, after):
        root.mkdir()
        (root / "dut.sv").write_text("assert (good);\nwire y=0;")
        (root / "tb.sv").write_text("checker")
    (after / "tb.sv").write_text("weakened")
    with pytest.raises(BenchmarkInputError, match="non-RTL"):
        bench.integrity(before, after, ["dut.sv"])
    (after / "tb.sv").write_text("checker")
    (after / "dut.sv").write_text("assert (1);\nwire y=1;")
    with pytest.raises(BenchmarkInputError, match="assertion"):
        bench.integrity(before, after, ["dut.sv"])


def test_comparison_rejects_missing_telemetry():
    assert bench.comparison({"arm": "A"}, {"arm": "B"})["status"] == "NOT_COMPARABLE"


def test_scorer_rejects_malformed_or_missing_required_fields(tmp_path):
    expected = {"root_cause_class": "logic", "primary_module": "dut", "primary_signal": "x",
                "causal_facts": [], "patch_invariants": [], "revalidation_stages": []}
    key, prediction = tmp_path / "key", tmp_path / "prediction"
    write_answer_key(key, "neutral", expected)
    prediction.write_text(json.dumps({"schema_version": 1, "challenge_id": "neutral",
                                      "root_cause_class": "logic", "primary_module": "dut",
                                      "primary_signal": "x", "causal_facts": [{}]}))
    assert not score_response(key, prediction)["exact_match"]


def test_arm_b_uses_same_packet_and_generic_runtime(tmp_path):
    _, path = config(tmp_path)
    root = tmp_path / "trial"
    bench.prepare(path, root)
    arm_a, arm_b = tmp_path / "arm-a", tmp_path / "arm-b"
    bench.handoff(path, root, arm_a, "A")
    bench.handoff(path, root, arm_b, "B")
    assert bench.inventory(arm_a / "input") == bench.inventory(arm_b / "input")
    assert not (arm_a / "runtime").exists()
    runtime = bench.inventory(arm_b / "runtime")
    assert "skills/eda-tool-engineering/scripts/stage_runtime.py" in runtime
    assert "skills/rtl-ppa-optimization/scripts/optimization_readiness.py" in runtime
    assert not any("blind_debug" in name or "/examples/" in name for name in runtime)


def test_comparison_requires_distinct_sessions_and_matched_conditions():
    common = {
        "challenge_id": "neutral", "packet_sha256": "packet", "model_identifier": "mock",
        "reasoning_effort": "high", "budget": {"tokens": 200},
        "scoring_sha256": "score", "regression_plan_sha256": "plan",
        "independent_execution": "PASS", "evidence_completeness": "PASS",
        "diagnosis_accuracy": {"exact_match": True}, "patch_correctness": "PASS",
        "regression_outcome": "PASS",
        "input_tokens": 100, "output_tokens": 20, "tool_calls": 3, "simulation_count": 2,
        "wall_clock_seconds": 4, "eda_runtime_seconds": 2,
    }
    a = {**common, "arm": "A", "session_id": "first"}
    b = {**common, "arm": "B", "session_id": "second", "tool_calls": 2}
    assert bench.comparison(a, b)["deltas_B_minus_A"]["tool_calls"] == -1
    assert bench.comparison(a, {**b, "session_id": "first"})["status"] == "NOT_COMPARABLE"
    assert bench.comparison(a, {**b, "reasoning_effort": "low"})["status"] == "NOT_COMPARABLE"
