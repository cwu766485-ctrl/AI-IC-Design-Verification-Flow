"""Read-only Phase 17/18 closeout. No launcher, regression, label or patch access.

Success counts are reconstructed from trusted campaign directories.
History is reported separately and never fills a slot in a later protocol.
"""
import argparse
import json
import math
from pathlib import Path
from statistics import mean

from runtime.phase17 import offline_gate, read, sha, trial_gate
from tools.phase17_audit import replay_events
from tools.phase17_cd import REGISTRATION

GOALS = {"input_tokens": 0.40, "uncached_input_tokens": 0.25,
         "tool_calls": 0.30, "end_to_end_wall_seconds": 0.20}
LOCALIZATION_TARGETS = {"top5": 0.80, "mrr": 0.60, "recall": 0.85, "log_compression": 0.95,
                        "citation_failures": 0}
METRICS = (*GOALS, "cached_input_tokens", "output_tokens", "total_tokens")
UNKNOWN = "UNKNOWN"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def number(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def reductions(left, right):
    return {key: (left[key] - right[key]) / left[key]
            if number(left.get(key)) and left[key] and number(right.get(key)) else UNKNOWN
            for key in GOALS}


def review_status(private, task, record):
    """Bind the independent regression and reviewer decision to the submission."""
    evaluation = private / "evaluation.json"
    review = private / "repair-review.json"
    if not evaluation.is_file():
        return "NOT_RUN"
    result = read(evaluation)
    if result["status"] != "PASS":
        return "FAIL"
    if not review.is_file():
        return "PARTIAL"
    receipt = read(review)
    screen = result["screen"]
    validation = Path(result["validation_path"])
    hashes = record["returned_hashes"]
    require(receipt["evaluation_sha256"] == sha(evaluation)
            and receipt["arm"] == record["arm"]
            and receipt["config_sha256"] == task["regression_plan_sha256"]
            and receipt["validation_sha256"] == sha(validation) == result["validation_sha256"]
            and receipt["validation_mode"] == result["cache"]
            and receipt["candidate_source_sha256"] == screen["candidate_source_sha256"]
            and receipt["candidate_diff_sha256"] == screen["candidate_diff_sha256"] == hashes["candidate.diff"]
            and result["diagnosis_sha256"] == hashes["diagnosis.json"]
            and result["qualified"] is (record["status"] == "PASS"),
            "repair receipt binding mismatch")
    checked = read(validation)
    require(checked["status"] == "PASS" and checked["candidate_source_hashes"] == screen["candidate_source_hashes"]
            and len(checked["stages"]) == result["stage_count"] > 0
            and all(s["status"] == "PASS" and s["exit_code"] == 0 for s in checked["stages"]),
            "incomplete independent regression")
    return "PASS" if receipt["decision"] == "PASS" else "FAIL"


def arm_result(root, attempt, task, plan, stage, sessions, final):
    arm, name = attempt["arm"], attempt["task"]
    private = root / (name + "-r1") / ("private-" + arm.lower())
    path = private / "experiment.json"
    row = {"arm": arm, "qualified": False, "review": "NOT_RUN", "citation": UNKNOWN,
           "total_tokens": attempt.get("actual_tokens") if number(attempt.get("actual_tokens")) else UNKNOWN}
    if not path.is_file():
        return {**row, "status": "MISSING"}, None
    record = read(path)
    budget = stage["matched_budget"]
    require(record["arm"] == arm and record["budget"] == budget
            and record["model_identifier"] == plan["model"] and record["reasoning_effort"] == plan["effort"]
            and record["packet_sha256"] == task["packet_sha256"]
            and record["status"] == attempt["status"]
            and record.get("model_attempted") == attempt.get("model_attempted"),
            "experiment differs from registered campaign")
    if arm in ("C", "D"):
        require(record["evidence_mode"] == {"C": "basic", "D": "hardware"}[arm]
                and record["hardware_config_sha256"] == task["hardware_config_sha256"]
                and (stage["split"] != "development" or
                     task["hardware_config_sha256"] == plan["development_analysis_config_sha256"][name]),
                "analysis configuration drift")
    session = record.get("session_id")
    if session and session != UNKNOWN:
        require(session not in sessions, "reused session")
        sessions.add(session)
    events = private / "events.jsonl"
    if not events.is_file():
        return {**row, "status": "MISSING"}, None
    require(sha(events) == record["events.jsonl_sha256"]
            and replay_events(events, record) == attempt.get("actual_tokens"), "usage replay mismatch")
    if record.get("model_attempted") is True:
        for filename in ("launch.json", "isolation.json"):
            require(sha(private / filename) == record[filename + "_sha256"], "changed launch receipt")
        launch = read(private / "launch.json")
        require(read(private / "isolation.json") == record["isolation"]
                and launch["model"] == plan["model"] and launch["reasoning_effort"] == plan["effort"]
                and launch["budget"] == budget and launch["fresh"] is True and launch["repair_mode"] is True
                and launch.get("hardware_config_sha256") == record.get("hardware_config_sha256"),
                "session isolation or launch receipt drift")
    for key in ("input_tokens", "cached_input_tokens", "output_tokens", "tool_calls",
                "simulation_count", "wall_clock_seconds", "end_to_end_wall_seconds"):
        if key in record and number(record[key]):
            row[key] = record[key]
    inp, cached = row.get("input_tokens"), row.get("cached_input_tokens")
    if number(inp) and number(cached) and cached <= inp:
        row["uncached_input_tokens"] = inp - cached
    if final:
        require(final["session_id"] == session and final["status"] == record["status"]
                and all(final[k] == row.get(k, UNKNOWN) for k in METRICS),
                "trusted results differ from experiment")
        row["citation"] = final["citation"] if final["citation"] in ("PASS", "FAIL") else UNKNOWN
    row["qualified"] = (record["status"] == "PASS" and record.get("model_attempted") is True
                        and record.get("independent_execution") == "PASS"
                        and record.get("isolation", {}).get("status") == "PASS"
                        and record.get("artifact_integrity") == "PASS" and not record.get("budget_violation")
                        and all(number(row.get(k)) for k in METRICS)
                        and row["total_tokens"] <= budget["tokens"] and row["tool_calls"] <= budget["tool_calls"]
                        and number(row.get("simulation_count")) and row["simulation_count"] <= budget["simulations"]
                        and number(row.get("wall_clock_seconds"))
                        and max(row["wall_clock_seconds"], row["end_to_end_wall_seconds"]) <= budget["wall_seconds"])
    row["review"] = review_status(private, task, record)
    row["status"] = "QUALIFIED" if row["qualified"] else "INELIGIBLE"
    row["experiment_sha256"] = sha(path)
    return row, record


def compare(root, stage, name, arms, records):
    pair = {"index": stage["tasks"].index(name) + 1, "arms": arms}
    if stage["split"] == "development":
        pair["task"] = name
    if len(arms) < 2 or None in records:
        return {**pair, "status": "PARTIAL", "trial_gate": "NOT_RUN"}
    gate = root / f"{stage['id']}-{name}-gate.json"
    passed, _ = trial_gate(*records)
    observed = read(gate)["proceed"] if gate.is_file() else None
    require(observed is not True or passed, "recorded gate contradicts frozen trial gate")
    if not all(r["qualified"] for r in arms):
        status = "INELIGIBLE"
    elif not passed or observed is False or any("FAIL" in (r["review"], r["citation"]) for r in arms):
        status = "FAIL"
    elif observed is not True or any(r["review"] != "PASS" or r["citation"] != "PASS" for r in arms):
        status = "PARTIAL"
    else:
        status = "PASS"
    return {**pair, "status": status, "trial_gate": "PASS" if passed else "FAIL",
            "recorded_gate": "PASS" if observed is True else "FAIL" if observed is False else UNKNOWN,
            "observed_reduction": reductions(*arms)}


def summarize(stage, pairs):
    rows = [row for pair in pairs for row in pair["arms"]]
    planned = stage["planned_attempts"]
    complete = len(rows) == planned
    totals = {}
    for arm in stage["arms"]:
        group = [row for row in rows if row["arm"] == arm]
        successes = sum(r["qualified"] and r["review"] == "PASS" for r in group)
        costs = {k: sum(r[k] for r in group) if group and all(number(r.get(k)) for r in group)
                 else UNKNOWN for k in METRICS}
        totals[arm] = {
            "attempts": len(group), "qualified": sum(r["qualified"] for r in group),
            "verified_repairs": sum(r["review"] == "PASS" for r in group),
            "qualified_verified_repairs": successes,
            "repair_rate": successes / len(group) if group else UNKNOWN,
            "totals": costs,
            "cost_per_qualified_repair": {k: v / successes if successes and v != UNKNOWN else UNKNOWN
                                          for k, v in costs.items()},
        }
    left, right = totals.values()
    delta = reductions(left["totals"], right["totals"]) if left["attempts"] == right["attempts"] else {}
    states = {pair["status"] for pair in pairs}
    status = ("NOT_RUN" if not rows else "FAIL" if "FAIL" in states else
              "INELIGIBLE" if "INELIGIBLE" in states else "PARTIAL" if not complete or "PARTIAL" in states else "PASS")
    evidence = (complete and any(r["review"] == "PASS" for r in rows)
                and all(r["review"] in ("PASS", "FAIL") and r["qualified"] for r in rows))
    non_regression = ("PASS" if right["repair_rate"] >= left["repair_rate"] else "FAIL") if evidence else UNKNOWN
    goals = {k: ("PASS" if delta[k] >= v else "FAIL") if status == "PASS" and delta.get(k, UNKNOWN) != UNKNOWN
             else UNKNOWN for k, v in GOALS.items()}
    return {"stage": stage["id"], "status": status, "planned": planned, "attempts": len(rows),
            "not_started": planned - len(rows), "pairs": pairs, "by_arm": totals,
            "observed_reduction": delta, "repair_non_regression": non_regression, "research_goals": goals}


def campaign(root, plan, sessions):
    root = Path(root).resolve()
    config = read(root / "plan.json")
    summary = read(root / "campaign-summary.json")
    registration = root.with_name(root.name + "-preregistered") / "receipt.json"
    grant = read(registration)
    stage = next((s for s in plan["stages"] if s["id"] == config["schedule"][0]["stage"]), None)
    require(stage is not None, "unregistered stage")
    schedule = [{"task": name, "arms": stage["arms"], "stage": stage["id"]} for name in stage["tasks"]]
    require(config["schedule"] == schedule and config["budget"] == stage["matched_budget"]
            and config["design"] == plan["design"] and grant["registration"] == REGISTRATION
            and grant["authorization"] == "APPROVED" and grant["campaign"] == str(root)
            and grant["stop_on_failed_pair"] is True and grant["gate"] == plan["gate"]
            and all(grant[k] == config[k] == plan[k] for k in ("model", "effort"))
            and all(grant[k] == stage[k] for k in ("arms", "tasks", "split"))
            and all(grant[k] == config[k] for k in ("max_attempts", "soft_total_tokens")),
            "unbound campaign or schedule drift")
    registered = grant.get("stage_config", grant)
    require(registered.get("matched_budget", registered.get("budget")) == config["budget"]
            and registered["reserves"] == config["historical_reserve_per_session"],
            "campaign budget or reserve drift")
    attempts = summary["attempts"]
    expected = [(stage["id"], name, arm) for name in stage["tasks"] for arm in stage["arms"]]
    actual = [(a["stage"], a["task"], a["arm"]) for a in attempts]
    require(actual == expected[:len(actual)] and len(actual) <= grant["max_attempts"]
            and summary["planned"] == len(expected) == summary["not_started"] + len(actual)
            and all(a.get("actual_tokens") is None or (type(a["actual_tokens"]) is int
                    and a["actual_tokens"] >= 0) for a in attempts)
            and sum(a.get("actual_tokens") or 0 for a in attempts) == summary["known_actual_tokens"]
            and sum(a.get("actual_tokens") is None for a in attempts) == summary["unknown_usage"],
            "schedule prefix or campaign accounting mismatch")
    expected_manifests = {root / (task + "-r1") / ("private-" + arm.lower()) / "experiment.json"
                          for _, task, arm in actual}
    require(set(root.glob("*-r1/private-*/experiment.json")) <= expected_manifests,
            "unreported experiment outside campaign summary")
    spent = 0
    for i, attempt in enumerate(attempts):
        completion = root / f"completion-{i + 1:02d}.json"
        require(not completion.exists() or read(completion) == attempt, "attempt completion drift")
        reserve = (2 - i % 2) * registered["reserves"][attempt["task"]]
        require(spent + reserve <= grant["soft_total_tokens"], "launch without required reserve")
        require(attempt.get("actual_tokens") is not None or i + 1 == len(attempts),
                "launch after missing usage")
        spent += attempt.get("actual_tokens") or 0
    tasks = {t["challenge_id"]: t for t in read(root / "tasks.json")}
    results = root / "results-final.json"
    final = read(results)["rows"] if results.is_file() else []
    if final:
        require([(r["stage"], r["task"], r["arm"]) for r in final] == actual, "incomplete trusted results")
    pairs = []
    for i in range(0, len(attempts), 2):
        name = attempts[i]["task"]
        require(tasks[name]["split"] == stage["split"], "wrong task split")
        rows, records = zip(*(arm_result(root, a, tasks[name], plan, stage, sessions,
                                        final[j] if final else None)
                              for j, a in enumerate(attempts[i:i+2], i)))
        pairs.append(compare(root, stage, name, list(rows), records))
    result = summarize(stage, pairs)
    if result["status"] == "PASS" and summary.get("stop_reason"):
        result.update(status="FAIL", protocol_violation="STOPPED_CAMPAIGN")
    if any(p["status"] != "PASS" for p in pairs[:-1]):
        result.update(status="FAIL", protocol_violation="EXPANDED_WITHOUT_PASS")
    return {**result, "registration_sha256": sha(registration),
            "campaign_sha256": sha(root / "campaign-summary.json"),
            "known_tokens": summary["known_actual_tokens"], "unknown_usage": summary["unknown_usage"],
            "stopped": bool(summary.get("stop_reason"))}


def localization(plan, offline):
    """Recompute the full research targets, separately from the trial admission gate."""
    if offline is None:
        return {"status": "NOT_RUN", "targets": LOCALIZATION_TARGETS}
    digest = sha(offline)
    require(digest == plan["offline_sha256"], "offline report digest mismatch")
    summary = read(offline)
    mode = plan["ranking_mode"]
    require(summary["schema"] == "phase16R" and summary["candidate_policy"] == plan["runtime_policy"]
            and offline_gate(summary, mode) == summary["gate"] == plan["gate"],
            "offline report differs from frozen trial gate")
    tasks = summary["tasks"]
    rows = [task["methods"][mode] for task in tasks]
    measured = {
        "top5": mean(row["top_5"] for row in rows),
        "mrr": mean(row["reciprocal_rank"] for row in rows),
        "recall": mean(row["relevant_rtl_recall"] for row in rows),
        "log_compression": next(t["compression"]["compression_ratio"] for t in tasks if t["task"] == "task02"),
        "citation_failures": sum(t["citation_failures"] for t in tasks),
    }
    passed = {k: measured[k] == target if k == "citation_failures" else measured[k] >= target
              for k, target in LOCALIZATION_TARGETS.items()}
    return {"status": "PASS" if all(passed.values()) else "FAIL", "sha256": digest,
            "development_tasks": len(rows), "targets": LOCALIZATION_TARGETS, "measured": measured, "passed": passed}


def coverage(groups):
    return {"attempts": sum(s["attempts"] for s in groups),
            "pairs_passed": sum(p["status"] == "PASS" for s in groups for p in s["pairs"]),
            "distinct_development_defects": len({p["task"] for s in groups for p in s["pairs"] if "task" in p}),
            "distinct_blind_defects": len({p["index"] for s in groups for p in s["pairs"] if "task" not in p})}


def assess(plan_path, campaigns=(), history=(), tests_passed=None, tests_total=None, offline=None):
    require(sha(plan_path) == REGISTRATION, "unregistered Phase 17 plan")
    plan = read(plan_path)
    localization_result = localization(plan, offline)
    sessions = set()
    previous = [campaign(path, plan, sessions) for path in history]
    current = [campaign(path, plan, sessions) for path in campaigns]
    index = {s["stage"]: s for s in current}
    require(len(index) == len(current), "cannot pool repeated stages")
    stages = [index.get(s["id"]) or summarize(s, []) for s in plan["stages"]]
    prior_ok = True
    for stage in stages:
        if not prior_ok and stage["attempts"]:
            stage.update(status="FAIL", protocol_violation="EARLIER_STAGE_NOT_PASSED")
        prior_ok = prior_ok and stage["status"] == "PASS"
    require((tests_passed is None and tests_total is None) or
            (type(tests_total) is int and type(tests_passed) is int and 0 <= tests_passed <= tests_total),
            "invalid suite counts")
    tests = "NOT_RUN" if not tests_total else "PASS" if tests_passed == tests_total else "FAIL"
    eligible = plan["eligible"] is True and all(v is True for v in plan["gate"].values())
    engineering = eligible and tests == "PASS"
    research = engineering and prior_ok and localization_result["status"] == "PASS" and all(
        s["repair_non_regression"] == "PASS" and set(s["research_goals"].values()) == {"PASS"} for s in stages)
    incomplete = not prior_ok or localization_result["status"] == "NOT_RUN" or tests == "NOT_RUN"
    return {"registration": REGISTRATION, "ranking_mode": plan["ranking_mode"], "offline_gate": plan["gate"],
            "localization_research": localization_result,
            "reported_tests": {"status": tests, "passed": tests_passed, "total": tests_total},
            "engineering": "PASS" if engineering else "INCOMPLETE" if tests == "NOT_RUN" and eligible else "FAIL",
            "phase17": "PASS" if prior_ok else "BLOCKED",
            "phase18": "PASS" if research else "BLOCKED" if incomplete else "FAIL",
            "first_incomplete_stage": next((s["stage"] for s in stages if s["status"] != "PASS"), None),
            "research_reduction_targets": GOALS, "stages": stages, "history": previous,
            "current_coverage": coverage(current), "coverage_including_history": coverage(previous + current),
            "known_tokens_all_attempts": sum(s["known_tokens"] for s in previous + current),
            "unknown_usage_all_attempts": sum(s["unknown_usage"] for s in previous + current),
            "actual_cost_currency": UNKNOWN}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--offline", type=Path, help="registered Phase 16R evaluation summary")
    parser.add_argument("--campaign", type=Path, action="append", default=[])
    parser.add_argument("--history", type=Path, action="append", default=[])
    parser.add_argument("--tests-passed", type=int)
    parser.add_argument("--tests-total", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = assess(args.plan, args.campaign, args.history, args.tests_passed, args.tests_total, args.offline)
    report = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.output:
        with args.output.open("x") as stream:
            stream.write(report)
    else:
        print(report, end="")


if __name__ == "__main__":
    main()
