import json
from pathlib import Path

import pytest

from runtime.diagnosis import DiagnosisError, cycle_accuracy, validate_details
from runtime.isolation import clean_environment, config_text, fresh_home
from runtime.model_adapter import command
from runtime.telemetry import Budget, Telemetry, UNKNOWN
from runtime.agent_launcher import ReplayGateway, benchmark


def test_generated_replay_client_prints_log_tail(tmp_path):
    import subprocess
    import sys

    from runtime.agent_launcher import CLIENT

    exchange = tmp_path / "exchange"
    exchange.mkdir()
    (exchange / "reply-1.json").write_text(json.dumps({"status": "PASS"}))
    log = exchange / "simulation-1.log"
    log.write_text("\n".join(f"LINE_{i:03d}" for i in range(160)))
    client = tmp_path / "reproduce.py"
    client.write_text(CLIENT)
    result = subprocess.run([sys.executable, str(client)], capture_output=True,
                            text=True, check=True, timeout=5)
    assert (exchange / "request-1").is_file()
    assert "LINE_009" not in result.stdout
    assert "LINE_010\n" in result.stdout and "LINE_159" in result.stdout
    assert str(log) in result.stdout


def details():
    return {"first_failure_cycle": "UNKNOWN", "failure_time": {"value": 35, "unit": "ns"},
            "root_cause": "state changes unexpectedly", "causal_propagation": ["state to output"],
            "related_signals": ["state"], "supporting_evidence": [
                {"path": "log.txt", "start_line": 1, "end_line": 1, "excerpt": "error"}],
            "proposed_fix": "preserve handshake", "confidence": .8}


def test_diagnosis_with_evidence(tmp_path):
    (tmp_path / "log.txt").write_text("error detected\n")
    assert validate_details(details(), tmp_path)["first_failure_cycle"] == UNKNOWN
    assert cycle_accuracy(details(), 3) == UNKNOWN
    assert cycle_accuracy({**details(), "first_failure_cycle": 3}, 3) is True


@pytest.mark.parametrize("change", [
    {"confidence": float("nan")}, {"confidence": 2}, {"first_failure_cycle": -1},
    {"first_failure_cycle": True}, {"failure_time": {"value": 25, "unit": "cycles"}},
    {"causal_propagation": []}, {"supporting_evidence": []},
    {"supporting_evidence": [{"path": "../private", "start_line": 1, "end_line": 1, "excerpt": "x"}]},
])
def test_diagnosis_rejects_invalid_fields(change):
    with pytest.raises(DiagnosisError):
        validate_details({**details(), **change})


def test_cited_evidence_must_exist_and_match(tmp_path):
    (tmp_path / "log.txt").write_text("different text")
    with pytest.raises(DiagnosisError, match="excerpt"):
        validate_details(details(), tmp_path)


def test_fresh_config_no_inherited_auth_or_context(tmp_path, monkeypatch):
    monkeypatch.setenv("APINEBULA_API_KEY", "synthetic-secret")
    private = tmp_path / "private"
    private.mkdir()
    auth = tmp_path / "auth.json"
    auth.write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {"test": "fixture"}}))
    cli = tmp_path / "bin/codex"
    workspace = tmp_path / "workspace"
    home, codex_home = fresh_home(cli, workspace, private, auth)
    env = clean_environment(home, codex_home)
    assert "APINEBULA_API_KEY" not in env
    assert set(p.name for p in codex_home.iterdir()) == {"auth.json", "config.toml"}
    assert (codex_home / "auth.json").stat().st_mode & 0o777 == 0o600
    policy = config_text(cli, workspace)
    assert 'enabled = false' in policy
    assert 'forced_login_method = "chatgpt"' in policy
    assert '"write"' in policy and '"read"' in policy
    argv = command(cli, workspace, "model", "medium", "test prompt")
    assert "--ephemeral" in argv and "resume" not in argv
    assert "--json" in argv


@pytest.mark.parametrize("auth", [
    {"auth_mode": "apikey", "OPENAI_API_KEY": "mock"},
    {"auth_mode": "chatgpt", "OPENAI_API_KEY": "mock", "tokens": {}},
    {"auth_mode": "chatgpt", "tokens": {}},
])
def test_reject_api_fallback(tmp_path, auth):
    p = tmp_path / "auth.json"
    p.write_text(json.dumps(auth))
    with pytest.raises(ValueError, match="ChatGPT"):
        fresh_home(tmp_path / "codex", tmp_path / "workspace", tmp_path, p)


def test_event_telemetry_deduplicates_tool_items_and_checks_budget():
    t = Telemetry(Budget(100, 1, 1, 20))
    assert t.record(0)["input_tokens"] == UNKNOWN
    t.consume({"type": "thread.started", "thread_id": "session"})
    item = {"id": "call", "type": "command_execution"}
    t.consume({"type": "item.started", "item": item})
    t.consume({"type": "item.completed", "item": item})
    assert t.record(1)["tool_calls"] == 1
    t.consume({"type": "turn.completed", "usage": {
        "input_tokens": 90, "output_tokens": 20, "cached_input_tokens": 10}})
    assert t.violation == "TOKEN_BUDGET"
    assert t.record(2)["cached_input_tokens"] == 10


def test_tool_budget_and_unapproved_tools():
    t = Telemetry(Budget(100, 1, 1, 20))
    for i in range(2):
        t.consume({"type": "item.started", "item": {"id": str(i), "type": "command_execution"}})
    assert t.violation == "TOOL_BUDGET"
    t = Telemetry(Budget(100, 1, 1, 20))
    t.consume({"type": "item.started", "item": {"id": "x", "type": "web_search"}})
    assert t.violation == "UNAPPROVED_TOOL"


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_invalid_budget(value):
    with pytest.raises(ValueError):
        Budget(value, 1, 1, 1)


def test_gateway_fixed_source_and_budget(tmp_path, monkeypatch):
    packet, private, exchange = [tmp_path / name for name in ("packet", "private", "exchange")]
    for root in (packet, private, exchange):
        root.mkdir()
    (packet / "source").mkdir()
    (packet / "source/dut.sv").write_text("synthetic")
    cfg = {"files": ["dut.sv"], "failure_signature": "intended",
           "stages": [{"name": "compile", "kind": "compile", "argv": ["mock"]},
                      {"name": "original", "kind": "failed_seed", "argv": ["mock"]}]}
    observed = []
    def fake_execute(work, stage, log, env=None):
        assert (work / "dut.sv").read_text() == "synthetic"
        assert "OPENAI_API_KEY" not in env
        observed.append(stage["name"])
        Path(log).write_text("intended")
        return {"status": "PASS" if stage["kind"] == "compile" else "FAIL",
                "name": stage["name"], "exit_code": 0, "seconds": .1}
    monkeypatch.setattr(benchmark, "execute", fake_execute)
    telemetry = Telemetry(Budget(100, 2, 1, 20))
    gateway = ReplayGateway(packet, cfg, private, exchange, telemetry)
    (exchange / "request-1").write_text("arbitrary shell command is ignored")
    gateway.poll(10)
    assert observed == ["compile", "original"]
    assert json.loads((exchange / "reply-1.json").read_text())["status"] == "PASS"
    assert telemetry.simulations == 1
    (exchange / "request-2").touch()
    gateway.poll(10)
    assert telemetry.violation == "SIMULATION_BUDGET"
    assert len(observed) == 2


def test_phase_two_comparison_distinct_from_full_repair():
    common = {"challenge_id": "c", "packet_sha256": "p", "model_identifier": "m",
              "reasoning_effort": "medium", "budget": {"tokens": 100},
              "scoring_sha256": "s", "regression_plan_sha256": "r",
              "independent_execution": "PASS", "evidence_completeness": "PASS",
              "diagnosis_accuracy": {"exact_match": False},
              "input_tokens": 10, "output_tokens": 10, "tool_calls": 2,
              "simulation_count": 1, "wall_clock_seconds": 2, "eda_runtime_seconds": 1}
    a = {**common, "arm": "A", "session_id": "a"}
    b = {**common, "arm": "B", "session_id": "b"}
    assert benchmark.comparison(a, b)["status"] == "NOT_COMPARABLE"
    assert benchmark.comparison(a, b, diagnosis_only=True)["status"] == "PASS"
    assert benchmark.comparison(a, {**b, "input_tokens": UNKNOWN}, diagnosis_only=True)["status"] == "NOT_COMPARABLE"


def test_stop_process_terminates_group():
    import subprocess
    import sys
    from runtime.agent_launcher import stop_process
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                               start_new_session=True)
    stop_process(process)
    assert process.poll() is not None


def test_campaign_plan_counts_distinct_tasks_and_matches_budget():
    from runtime.experiment_plan import plan
    tasks = [{"challenge_id": f"task{i}", "origin": "historical" if i < 5 else "mutation"}
             for i in range(6)]
    p = plan(tasks, "m", "medium", Budget(100, 10, 2, 90))
    assert p["distinct_tasks"] == 6 and p["planned_runs"] == 36
    for i in range(0, len(p["trials"]), 2):
        a, b = p["trials"][i:i+2]
        assert {a["arm"], b["arm"]} == {"A", "B"}
        assert a["budget"] == b["budget"] and a["challenge_id"] == b["challenge_id"]
    with pytest.raises(ValueError, match="unique"):
        plan(tasks + [tasks[0]], "m", "medium", Budget(100, 10, 2, 90))


def test_campaign_summary_does_not_count_blocked_or_duplicate_trials():
    from runtime.experiment_plan import summarize
    row = {"session_id": "unique", "challenge_id": "task1", "independent_execution": "PASS",
           "patch_correctness": "PASS", "input_tokens": 10, "output_tokens": 5}
    report = summarize([row, {"independent_execution": "BLOCKED"}])
    assert report["verified_repairs"] == 1 and report["independent_runs"] == 1
    assert report["cost_per_verified_fix"] == UNKNOWN
    assert report["tool_calls"] == UNKNOWN
    with pytest.raises(ValueError, match="duplicate"):
        summarize([row, row])


def test_semantic_review_rejects_incomplete_validation(tmp_path, monkeypatch):
    from runtime.review import record_review
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"challenge_id": "x", "stages": [{"name": "compile"}, {"name": "directed"}]}))
    evaluator = tmp_path / "evaluator"
    evaluator.mkdir()
    (evaluator / "seal.json").write_text(json.dumps({"config_sha256": benchmark.sha(config), "files": {}}))
    (tmp_path / "packet").mkdir()
    output = evaluator / "A-validation"
    output.mkdir()
    (output / "validation.json").write_text(json.dumps({"status": "PASS", "stages": [
        {"name": "compile", "status": "PASS"}]}))
    monkeypatch.setattr(benchmark, "frozen_response", lambda root, arm: tmp_path)
    with pytest.raises(ValueError, match="complete"):
        record_review(config, tmp_path, "A", "PASS", "reviewer", "reason")


def test_v1_freeze_diagnosis_without_patch_and_reject_bad_citation(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"challenge_id": "x"}))
    root = tmp_path / "trial"
    packet = root / "packet"
    packet.mkdir(parents=True)
    (packet / "log.txt").write_text("error detected\n")
    evaluator = root / "evaluator"
    evaluator.mkdir()
    benchmark.write(evaluator / "seal.json", {
        "config_sha256": benchmark.sha(config), "files": benchmark.inventory(packet)})
    settings = {"model": "mock", "budget": {"tokens": 100}, "reasoning_effort": "medium"}
    benchmark.write(evaluator / "A-handoff.json", settings)
    attestation = tmp_path / "attestation.json"
    attestation.write_text(json.dumps({**settings, "challenge_id": "x", "arm": "A",
        "session_id": "mock", "isolation_review": "PASS", "diagnosis_only": True,
        "handoff_sha256": benchmark.sha(evaluator / "A-handoff.json")}))
    response = tmp_path / "response"
    response.mkdir()
    diagnosis = {"schema_version": 1, "challenge_id": "x", "root_cause_class": "logic",
                 "primary_module": "module", "primary_signal": "signal",
                 "causal_facts": ["fact"], "patch_invariants": ["invariant"],
                 "revalidation_stages": ["regression"], "diagnosis_details": details()}
    path = response / "diagnosis.json"
    diagnosis["diagnosis_details"]["supporting_evidence"][0]["excerpt"] = "fabricated"
    path.write_text(json.dumps(diagnosis))
    with pytest.raises(DiagnosisError, match="excerpt"):
        benchmark.freeze(config, root, response, "A", attestation)
    diagnosis["diagnosis_details"] = details()
    path.write_text(json.dumps(diagnosis))
    assert benchmark.freeze(config, root, response, "A", attestation)["status"] == "PASS"
    assert benchmark.validate(config, root, "A")["status"] == "NOT_RUN"


def test_campaign_statistics_matched_and_defect_level():
    from runtime.campaign_statistics import summarize, summarize_by_budget, sign_test
    common = {"cohort":"p", "challenge_id":"t", "origin":"historical", "repeat":1,
              "model_identifier":"m", "reasoning_effort":"medium", "budget":{"tokens":100},
              "packet_sha256":"p", "regression_plan_sha256":"r",
              "independent_execution":"PASS", "isolation_status":"PASS",
              "input_tokens":10, "output_tokens":2, "tool_calls":1, "simulation_count":1,
              "wall_clock_seconds":10, "eda_runtime_seconds":1,
              "semantic_root_cause":"PASS", "strict_root_cause":"FAIL",
              "verified_repair":"PASS", "regression_outcome":"PASS"}
    a={**common,"arm":"A","session_id":"1"}
    b={**common,"arm":"B","session_id":"2","input_tokens":20}
    c={**a,"repeat":2,"session_id":"3"}
    d={**b,"repeat":2,"session_id":"4","input_tokens":30}
    report=summarize([a,b,c,d])
    assert report["strata"]["p/historical"]["distinct_matched_defects"]==1
    assert report["strata"]["p/historical"]["defect_level_deltas"]["input_tokens"]["median_B_minus_A"]==15
    assert sign_test([1,1,1])==.25
    assert sign_test([0])=="UNKNOWN"
    assert summarize([a,{**b,"independent_execution":"BLOCKED"}])["pairs"][0]["status"]=="NOT_COMPARABLE"
    pooled = summarize_by_budget([a, b, {**c, "cohort": "supplement", "repeat": 1},
                                  {**d, "cohort": "supplement", "repeat": 1}])
    assert len(pooled["strata"]) == 1
    assert len(pooled["pairs"]) == 2
    assert next(iter(pooled["strata"].values()))["distinct_matched_defects"] == 1


def test_semantic_rubric_receipt_is_pinned(tmp_path):
    from runtime.semantic_score import anonymize, record_judgment, join_judgments, CRITERIA, digest
    diagnosis=tmp_path/"diagnosis.json"
    diagnosis.write_text(json.dumps({"challenge_id":"x","root_cause_class":"logic","primary_module":"m",
        "primary_signal":"s","causal_facts":["fact"],"patch_invariants":["inv"],"diagnosis_details":details()}))
    rubric=tmp_path/"rubric.json"; rubric.write_text(json.dumps({"tasks":{"x":{}}}))
    result=anonymize([{"diagnosis":str(diagnosis),"arm":"A"}],rubric,tmp_path/"neutral")
    rid=next(iter(result["records"]))
    neutral=tmp_path/"neutral"/f"{rid}.json"
    assert "arm" not in json.loads(neutral.read_text())
    receipt=record_judgment(neutral,rubric,dict.fromkeys(CRITERIA,"PASS"),dict.fromkeys(CRITERIA,"supported"),
        "reviewer",rubric_sha256=result["rubric_sha256"])
    assert receipt["neutral_sha256"]==digest(neutral)
    judgments = tmp_path / "judgments"
    judgments.mkdir()
    judgment = judgments / neutral.name
    judgment.write_text(json.dumps(receipt))
    assert join_judgments(result, neutral.parent, judgments, rubric)[0]["status"] == "REVIEWED"
    receipt["challenge_id"] = "unrelated"
    judgment.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="disagrees"):
        join_judgments(result, neutral.parent, judgments, rubric)
    rubric.write_text("{}")
    with pytest.raises(ValueError,match="rubric changed"):
        record_judgment(neutral,rubric,dict.fromkeys(CRITERIA,"PASS"),dict.fromkeys(CRITERIA,"supported"),
            "reviewer",rubric_sha256=result["rubric_sha256"])


def test_cached_validation_integrity(tmp_path):
    from runtime.campaign_evaluator import verify_cached
    (tmp_path/"candidate").mkdir()
    src=tmp_path/"candidate"/"rtl.sv"
    src.write_text("module m; endmodule")
    log=tmp_path/"compile.log"
    log.write_text("PASS")
    report=tmp_path/"validation.json"
    expected={"rtl.sv":benchmark.sha(src)}
    report.write_text(json.dumps({"status":"PASS","candidate_source_hashes":expected,
        "stages":[{"name":"compile","status":"PASS","log_sha256":benchmark.sha(log)}]}))
    assert verify_cached(report,expected)["status"]=="PASS"
    log.write_text("changed")
    with pytest.raises(ValueError,match="evidence changed"):
        verify_cached(report,expected)


def test_campaign_rejects_unmatched_plan_before_launch(tmp_path):
    from runtime.campaign import run

    root = tmp_path / "campaign"
    common = {"challenge_id": "task", "repeat": 1, "model": "m", "reasoning_effort": "medium",
              "budget": {"tokens": 100}, "packet_sha256": "input", "regression_plan_sha256": "plan"}
    trials = [{**common, "arm": "A"}, {**common, "arm": "B", "budget": {"tokens": 200}}]
    with pytest.raises(ValueError, match="unmatched experiment conditions"):
        run(root, {"trials": trials}, [{"challenge_id": "task"}], tmp_path, 1)
    assert not root.exists()


def test_integrity_audit_aggregates_commands_without_raw_data():
    from runtime.integrity_audit import command_metrics

    def event(command, output='', code=0):
        return {'type': 'item.completed', 'item': {'type': 'command_execution',
                'command': command, 'aggregated_output': output, 'exit_code': code}}

    events = [event('cat bundle/input/source/rtl/example.sv', 'private-output'),
              event('rg pattern bundle/input/source/rtl/example.sv', 'result'),
              event('python3 reproduce.py', 'SyntaxError: unterminated string literal', 1),
              event('python bundle/runtime/optimization_readiness.py capture')]
    result = command_metrics(events)
    assert result['completed_commands'] == 4
    assert result['repeat_literal_input_references'] == 1
    assert result['replay_client_syntax_errors'] == 1
    assert result['successful_evidence_capture_commands'] == 1
    assert 'private-output' not in json.dumps(result)
    assert 'example.sv' not in json.dumps(result)


def test_integrity_audit_preserves_exact_citation_rule(tmp_path):
    from runtime.integrity_audit import citation_issue_counts

    (tmp_path / 'log.txt').write_text('first\n  second\nthird\n')
    diagnosis = {'diagnosis_details': {'supporting_evidence': [
        {'path': 'log.txt', 'start_line': 1, 'end_line': 2, 'excerpt': 'first\nsecond'},
        {'path': 'log.txt', 'start_line': 1, 'end_line': 1, 'excerpt': 'first'},
        {'path': 'log.txt', 'start_line': 3, 'end_line': 3, 'excerpt': 'first'},
    ]}}
    assert citation_issue_counts(diagnosis, tmp_path) == {
        'whitespace_normalized_only': 1, 'exact': 1, 'exact_elsewhere': 1}
