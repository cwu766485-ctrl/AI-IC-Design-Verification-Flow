"""Synthetic trusted receipts only. These tests never open a benchmark or run a model."""
import json

import pytest

from runtime.phase16r import POLICY
from runtime.phase17 import offline_gate, read, sha, trial_gate
from tools import phase18_verdict as verdict


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    return path


@pytest.fixture
def plan(tmp_path, monkeypatch):
    stages = []
    for name, arms in [("CD", "CD"), ("AD", "AD"), ("BD", "BD"),
                       ("budget100K", "CD"), ("budget250K", "CD"), ("budget1M", "CD"), ("heldout", "AD")]:
        task = "blind-identifier" if name == "heldout" else "demo"
        stages.append({"id": name, "tasks": [task], "arms": list(arms), "planned_attempts": 2,
                       "split": "heldout" if name == "heldout" else "development",
                       "matched_budget": {"tokens": 500, "tool_calls": 50, "simulations": 2, "wall_seconds": 600}})
    summary = {"schema": "phase16R", "candidate_policy": POLICY, "heldout_evaluated": 0,
               "tasks": [{"task": f"task{i:02}", "methods": {"R12": {"top_5": True, "reciprocal_rank": 1.0,
                           "relevant_rtl_recall": 0.85}}, "citation_failures": 0,
                           "compression": {"compression_ratio": 0.95}} for i in range(1, 7)]}
    summary["gate"] = offline_gate(summary)
    offline = write(tmp_path / "summary.json", summary)
    path = write(tmp_path / "registered.json", {"design": "phase17-four-arm", "model": "demo", "effort": "medium",
                 "stages": stages, "eligible": True, "gate": summary["gate"], "ranking_mode": "R12",
                 "runtime_policy": POLICY, "offline_sha256": sha(offline),
                 "development_analysis_config_sha256": {"demo": "config"}})
    monkeypatch.setattr(verdict, "REGISTRATION", sha(path))
    return path


def stage_dir(plan, index=0, *, identifier=None, d_input=50, c_input=100, count=2):
    frozen = read(plan)
    stage = frozen["stages"][index]
    name = stage["id"]
    task = stage["tasks"][0]
    root = plan.parent / (identifier or name)
    budget = stage["matched_budget"]
    common = {"model": "demo", "effort": "medium", "soft_total_tokens": 2000, "max_attempts": 2}
    write(root / "plan.json", {**common, "design": frozen["design"], "budget": budget,
          "historical_reserve_per_session": {task: 600},
          "schedule": [{"task": task, "stage": name, "arms": stage["arms"]}]})
    write(root.with_name(root.name + "-preregistered") / "receipt.json",
          {**common, "registration": sha(plan), "campaign": str(root), "stop_on_failed_pair": True,
           "arms": stage["arms"], "tasks": stage["tasks"], "gate": frozen["gate"],
           "split": stage["split"], "authorization": "APPROVED", "budget": budget, "reserves": {task: 600}})
    write(root / "tasks.json", [{"challenge_id": task, "split": stage["split"], "hardware_config_sha256": "config",
                                 "packet_sha256": "packet", "regression_plan_sha256": "regression"}])
    attempts, records, rows = [], [], []
    for arm in stage["arms"][:count]:
        private = root / (task + "-r1") / ("private-" + arm.lower())
        private.mkdir(parents=True)
        inp, calls, wall = (d_input, 1, 8) if arm == "D" else (c_input, 2, 10)
        total = inp + 10
        ok = total <= budget["tokens"]
        session = "private-session-" + root.name + arm
        usage = {"input_tokens": inp, "cached_input_tokens": 0, "output_tokens": 10}
        events = [{"type": "thread.started", "thread_id": session},
                  *({"type": "item.completed", "item": {"type": "command_execution", "id": str(i)}}
                    for i in range(calls)), {"type": "turn.completed", "usage": usage}]
        event_path = private / "events.jsonl"
        event_path.write_text("".join(json.dumps(e) + "\n" for e in events))
        record = {**usage, "status": "PASS" if ok else "BLOCKED", "model_attempted": True, "arm": arm,
                  "model_identifier": "demo", "reasoning_effort": "medium", "packet_sha256": "packet",
                  "budget": budget, "hardware_config_sha256": "config",
                  "evidence_mode": "hardware" if arm == "D" else "basic",
                  "session_id": session, "independent_execution": "PASS" if ok else "BLOCKED",
                  "events.jsonl_sha256": sha(event_path), "event_count": len(events),
                  "tool_calls": calls, "simulation_count": 2, "wall_clock_seconds": wall,
                  "end_to_end_wall_seconds": wall, "isolation": {"status": "PASS"}, "stages": [{"status": "PASS"}],
                  "artifact_integrity": "PASS", "repair_status": "PATCH_SUBMITTED", "submitted_status": "PATCH_SUBMITTED",
                  "returned_hashes": {"candidate.diff": "patch", "diagnosis.json": "diagnosis"}}
        record["isolation.json_sha256"] = sha(write(private / "isolation.json", record["isolation"]))
        record["launch.json_sha256"] = sha(write(private / "launch.json", {
            "budget": budget, "model": "demo", "reasoning_effort": "medium",
            "hardware_config_sha256": "config", "fresh": True, "repair_mode": True}))
        records.append(record)
        write(private / "experiment.json", record)
        validation = write(private / "validation.json", {"status": "PASS", "candidate_source_hashes": ["source"],
                           "stages": [{"status": "PASS", "exit_code": 0}]})
        evaluation = write(private / "evaluation.json", {"status": "PASS", "qualified": ok, "stage_count": 1,
                           "validation_path": str(validation), "validation_sha256": sha(validation),
                           "cache": "EXECUTED", "diagnosis_sha256": "diagnosis",
                           "screen": {"candidate_source_hashes": ["source"], "candidate_source_sha256": "source",
                                      "candidate_diff_sha256": "patch"}})
        write(private / "repair-review.json", {"arm": arm, "evaluation_sha256": sha(evaluation),
              "config_sha256": "regression", "validation_sha256": sha(validation), "decision": "PASS",
              "validation_mode": "EXECUTED", "candidate_source_sha256": "source", "candidate_diff_sha256": "patch"})
        identifying = {"task": task, "arm": arm, "stage": name, "status": record["status"]}
        attempts.append({**identifying, "actual_tokens": total, "model_attempted": True})
        rows.append({**identifying, **usage, "uncached_input_tokens": inp, "total_tokens": total,
                     "end_to_end_wall_seconds": wall, "tool_calls": calls, "session_id": session, "citation": "PASS"})
    if count == 2:
        write(root / f"{name}-{task}-gate.json", {"proceed": trial_gate(*records)[0]})
    write(root / "results-final.json", {"rows": rows})
    write(root / "campaign-summary.json", {"attempts": attempts, "planned": 2, "not_started": 2-count,
          "known_actual_tokens": sum(r["actual_tokens"] for r in attempts), "unknown_usage": 0})
    return root


def test_history_never_fills_current_slots(plan):
    old = stage_dir(plan, identifier="old", c_input=510)
    current = stage_dir(plan, count=1)
    result = verdict.assess(plan, [current], [old], 374, 374)
    assert result["engineering"] == "PASS" and result["phase17"] == result["phase18"] == "BLOCKED"
    assert result["known_tokens_all_attempts"] == 690
    assert result["coverage_including_history"]["distinct_development_defects"] == 1
    assert result["coverage_including_history"]["attempts"] == 3
    assert result["history"][0]["status"] == "INELIGIBLE"
    assert result["history"][0]["by_arm"]["C"]["verified_repairs"] == 1
    assert result["history"][0]["by_arm"]["C"]["qualified_verified_repairs"] == 0
    assert result["stages"][0]["status"] == "PARTIAL"
    assert result["stages"][0]["repair_non_regression"] == "UNKNOWN"
    assert verdict.assess(plan, history=[old])["stages"][0]["status"] == "NOT_RUN"


def test_strict_order_and_complete_research_verdict(plan):
    roots = [stage_dir(plan, index) for index in range(7)]
    skipped = verdict.assess(plan, roots[1:])
    assert skipped["stages"][1]["protocol_violation"] == "EARLIER_STAGE_NOT_PASSED"
    assert skipped["phase17"] == "BLOCKED"
    assert verdict.assess(plan, roots[:1])["first_incomplete_stage"] == "AD"
    assert verdict.assess(plan, roots, tests_passed=374, tests_total=374)["phase18"] == "BLOCKED"
    full = verdict.assess(plan, roots, tests_passed=374, tests_total=374, offline=plan.parent / "summary.json")
    assert full["phase17"] == full["phase18"] == "PASS"
    assert full["current_coverage"]["distinct_blind_defects"] == 1
    assert full["stages"][0]["by_arm"]["D"]["cost_per_qualified_repair"]["total_tokens"] == 60
    assert "blind-identifier" not in json.dumps(full) and "private-session" not in json.dumps(full)
    assert verdict.assess(plan, roots, tests_passed=373, tests_total=374)["phase18"] != "PASS"


def test_trial_and_research_thresholds_are_separate(plan):
    roots = [stage_dir(plan, index, d_input=75) for index in range(7)]
    result = verdict.assess(plan, roots, tests_passed=374, tests_total=374, offline=plan.parent / "summary.json")
    assert result["phase17"] == "PASS" and result["phase18"] == "FAIL"
    assert result["stages"][0]["research_goals"]["input_tokens"] == "FAIL"
    assert result["stages"][0]["research_goals"]["uncached_input_tokens"] == "PASS"


def test_missing_review_is_not_a_repair_and_failed_review_regresses(plan):
    root = stage_dir(plan)
    path = root / "demo-r1/private-d/repair-review.json"
    review = read(path)
    path.unlink()
    stage = verdict.assess(plan, [root])["stages"][0]
    assert stage["status"] == "PARTIAL" and stage["repair_non_regression"] == "UNKNOWN"
    write(path, {**review, "decision": "FAIL"})
    stage = verdict.assess(plan, [root])["stages"][0]
    assert stage["status"] == "FAIL" and stage["repair_non_regression"] == "FAIL"


@pytest.mark.parametrize("file", ["events.jsonl", "validation.json", "evaluation.json", "isolation.json", "launch.json"])
def test_rejects_modified_receipts(plan, file):
    root = stage_dir(plan)
    with (root / "demo-r1/private-d" / file).open("a") as stream:
        stream.write(" ")
    with pytest.raises(ValueError):
        verdict.assess(plan, [root])


def test_rejects_duplicate_and_stale_records(plan):
    root = stage_dir(plan)
    with pytest.raises(ValueError, match="reused session"):
        verdict.assess(plan, [root], [root])
    with plan.open("a") as stream:
        stream.write(" ")
    with pytest.raises(ValueError, match="unregistered"):
        verdict.assess(plan, [root])


def test_missing_usage_counts_against_coverage(plan):
    root = stage_dir(plan)
    summary = read(root / "campaign-summary.json")
    summary["attempts"][1]["actual_tokens"] = None
    write(root / "campaign-summary.json", {**summary, "known_actual_tokens": 110, "unknown_usage": 1})
    (root / "demo-r1/private-d/experiment.json").unlink()
    result = verdict.assess(plan, [root])
    assert result["unknown_usage_all_attempts"] == 1
    assert result["stages"][0]["status"] == "PARTIAL"
    assert result["stages"][0]["by_arm"]["D"]["attempts"] == 1
    assert result["stages"][0]["by_arm"]["D"]["totals"]["total_tokens"] == "UNKNOWN"


def test_research_recall_can_fail_after_passing_admission(plan, monkeypatch):
    offline = plan.parent / "summary.json"
    summary = read(offline)
    for task in summary["tasks"]:
        task["methods"]["R12"]["relevant_rtl_recall"] = 0.79
    write(offline, summary)
    with pytest.raises(ValueError, match="offline report digest"):
        verdict.assess(plan, offline=offline)
    write(plan, {**read(plan), "offline_sha256": sha(offline)})
    monkeypatch.setattr(verdict, "REGISTRATION", sha(plan))
    roots = [stage_dir(plan, index) for index in range(7)]
    result = verdict.assess(plan, roots, tests_passed=374, tests_total=374, offline=offline)
    assert all(result["offline_gate"].values()) and result["phase17"] == "PASS"
    assert result["engineering"] == "PASS" and result["phase18"] == "FAIL"
    assert result["localization_research"]["passed"]["recall"] is False
    assert result["localization_research"]["measured"]["recall"] == 0.79


def test_unreported_session_is_not_dropped(plan):
    root = stage_dir(plan, count=1)
    write(root / "demo-r1/private-d/experiment.json", {})
    with pytest.raises(ValueError, match="unreported experiment"):
        verdict.assess(plan, [root])


def test_trial_gate_and_citation_cannot_be_replaced_by_successful_regression(plan):
    root = stage_dir(plan, d_input=80)
    stage = verdict.assess(plan, [root])["stages"][0]
    assert stage["status"] == "FAIL" and stage["pairs"][0]["trial_gate"] == "FAIL"
    write(root / "CD-demo-gate.json", {"proceed": True})
    with pytest.raises(ValueError, match="frozen trial gate"):
        verdict.assess(plan, [root])
    root = stage_dir(plan, identifier="bad-citation")
    results = read(root / "results-final.json")
    results["rows"][1]["citation"] = "FAIL"
    write(root / "results-final.json", results)
    assert verdict.assess(plan, [root])["stages"][0]["status"] == "FAIL"


def test_campaign_stop_cannot_be_lost_when_all_rows_exist(plan):
    root = stage_dir(plan)
    path = root / "campaign-summary.json"
    write(path, {**read(path), "stop_reason": "interrupted before acceptance"})
    stage = verdict.assess(plan, [root])["stages"][0]
    assert stage["status"] == "FAIL" and stage["protocol_violation"] == "STOPPED_CAMPAIGN"
