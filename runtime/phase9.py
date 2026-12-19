"""Sequential, budget-gated four-arm V1.1 controlled experiment campaign."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from runtime.campaign_evaluator import benchmark
from runtime.telemetry import Budget

SCHEDULE = [("E2", "task02", ("A", "D")), ("E3", "task03", ("A", "D")),
            ("E3", "task06", ("A", "D")), ("E4", "task02", ("B", "C")),
            ("E4", "task03", ("B", "C")), ("E4", "task06", ("B", "C"))]
MAX_ATTEMPTS = 12
SOFT_TOTAL = 6_000_000
MATCHED = Budget(500_000, 50, 2, 600)


def usage(receipt):
    values = [receipt.get(name) for name in ("input_tokens", "output_tokens")]
    return sum(values) if all(type(value) is int and value >= 0 for value in values) else None


def gate(first, second):
    """Pre-registered E2 expansion gate. Improvements must be observed."""
    if any(row.get("isolation", {}).get("status") != "PASS" or not row.get("session_id")
           or row.get("session_id") == "UNKNOWN" for row in (first, second)):
        return False, "isolation or real-session evidence incomplete"
    if usage(first) is None or usage(second) is None:
        return False, "provider usage unavailable"
    if not all(any(stage["status"] == "PASS" for stage in row.get("stages", [])) for row in (first, second)):
        return False, "original public reproduction incomplete"
    if second.get("repair_status") not in {"PATCH_SUBMITTED", "BUDGET_EXCEEDED"} or second.get("submitted_status") != "PATCH_SUBMITTED":
        return False, "D did not return a materialized patch submission"
    if second.get("artifact_integrity") != "PASS":
        return False, "D artifact integrity incomplete"
    if second["input_tokens"] > first["input_tokens"] * 1.10:
        return False, "D input tokens worsened by more than 10 percent"
    if second["input_tokens"] >= first["input_tokens"] and second["tool_calls"] >= first["tool_calls"]:
        return False, "neither input tokens nor tool calls improved"
    return True, "observed input or tool-call improvement with intact D submission"


def reserve(history, task):
    totals = [usage(row) for row in history if row["challenge_id"] == task]
    if not totals or any(total is None for total in totals):
        raise ValueError("historical worst-case usage unavailable")
    return max(totals)


def run(root, catalog, history, key_dir, model, effort, *, schedule=None,
        matched=MATCHED, soft_total=SOFT_TOTAL, max_attempts=MAX_ATTEMPTS,
        split="development", reserve_by_task=None, design="phase9-four-arm", pair_gate=None):
    root = Path(root).resolve()
    repo = Path(__file__).resolve().parents[1]
    if root.is_relative_to(repo):
        raise ValueError("campaign must stay outside repository")
    schedule = SCHEDULE if schedule is None else schedule
    tasks = {row["challenge_id"]: row for row in catalog if row["split"] == split}
    if not schedule or not all(task in tasks and len(arms)==2 and len(set(arms))==2 for _,task,arms in schedule):
        raise ValueError("invalid campaign schedule or task split")
    # Repeated arms for a single task would collide with the frozen pair directory.
    scheduled_arms = [(task,arm) for _,task,arms in schedule for arm in arms]
    if len(scheduled_arms)!=len(set(scheduled_arms)):
        raise ValueError("repeated task/arm requires separate campaign")
    if type(soft_total) is not int or soft_total<=0 or type(max_attempts) is not int or max_attempts<=0:
        raise ValueError("invalid campaign budget")
    task_ids = {task for _,task,_ in schedule}
    reserves = {task:reserve(history,task) for task in task_ids} if reserve_by_task is None else dict(reserve_by_task)
    if any(type(reserves.get(task)) is not int or reserves[task]<=0 for task in task_ids):
        raise ValueError("missing conservative reserve")
    planned=len(scheduled_arms)
    root.mkdir(mode=0o700)
    plan = {"design": design, "model": model, "effort": effort,
            "budget": vars(matched), "soft_total_tokens": soft_total,
            "max_attempts": max_attempts, "historical_reserve_per_session": reserves,
            "schedule": [{"stage": stage, "task": task, "arms": list(arms)} for stage, task, arms in schedule],
            "gate": (pair_gate.__name__ if pair_gate else "E2 D intact materialized patch submission, measured usage, reproduction, no >10% input worsening, input or tool count improves"),
            "token_budget_enforcement": "post_session_soft_qualification"}
    benchmark.write(root / "plan.json", plan)
    benchmark.write(root / "tasks.json", list(tasks.values()))
    canary = root / "private-canary"
    canary.write_text("trusted evaluator canary")
    attempts = []
    used = 0
    stop = None
    try:
        for stage, task_id, arms in schedule:
            # Reserve worst observed task consumption for the entire next pair.
            # No concurrent launches and no automatic retries.
            if len(attempts) + len(arms) > max_attempts or used + len(arms) * reserves[task_id] > soft_total:
                stop = f"{stage}/{task_id}: insufficient conservative pair reserve"
                break
            task = tasks[task_id]
            pair = root / f"{task_id}-r1"
            trial = pair / "trial"
            if not trial.exists():
                pair.mkdir(mode=0o700)
                trial.mkdir(mode=0o700)
                import shutil
                source = Path(task["source_trial"])
                seal = benchmark.read(source / "evaluator/seal.json")
                benchmark.check_tree(source / "packet", seal["files"])
                if benchmark.sha(source / "packet/challenge.json") != task["packet_sha256"] or benchmark.sha(task["config"]) != task["regression_plan_sha256"]:
                    raise ValueError("registered task seal mismatch")
                shutil.copytree(source / "packet", trial / "packet")
                (trial / "evaluator").mkdir(mode=0o700)
                shutil.copyfile(source / "evaluator/seal.json", trial / "evaluator/seal.json")
                benchmark.write(pair / "budget.json", vars(matched))
            receipts = []
            for arm in arms:
                if used + reserves[task_id] > soft_total:
                    stop = f"{stage}/{task_id}/{arm}: insufficient remaining reserve"
                    break
                private, workspace = pair / f"private-{arm.lower()}", pair / f"arm-{arm.lower()}"
                args = [sys.executable, "-m", "runtime.agent_launcher", "--phase9", "--repair-mode",
                        "--config", task["config"], "--trial", str(trial), "--workspace", str(workspace),
                        "--private", str(private), "--arm", arm, "--model", model, "--effort", effort,
                        "--budget", str(pair / "budget.json"), "--deny-probe", str(canary),
                        "--deny-probe", str(key_dir / f"{task_id}.json"), "--deny-probe", str(repo / ".git/HEAD")]
                for other in "abcd":
                    for path in (pair / f"private-{other}/returned/diagnosis.json", pair / f"arm-{other}/output/diagnosis.json"):
                        if path.is_file():
                            args += ["--deny-probe", str(path)]
                if arm in {"C", "D"}:
                    if benchmark.sha(task["hardware_config"]) != task["hardware_config_sha256"]:
                        raise ValueError("hardware config changed")
                    args += ["--hardware-config", task["hardware_config"]]
                print(f"START {stage} {task_id} {arm} actual_used={used}", flush=True)
                attempt = {"stage": stage, "task": task_id, "arm": arm, "status": "LAUNCH_REQUESTED"}
                benchmark.write(root / f"attempt-{len(attempts)+1:02d}.json", attempt)
                attempts.append(attempt)
                with (pair / f"launcher-{arm}.log").open("x") as log:
                    process = subprocess.run(args, cwd=repo, stdout=log, stderr=subprocess.STDOUT)
                manifest = private / "experiment.json"
                receipt = benchmark.read(manifest) if manifest.exists() else {}
                total = usage(receipt)
                attempts[-1] = {**attempt, "status": receipt.get("status", "BLOCKED"),
                                "launcher_rc": process.returncode, "actual_tokens": total,
                                "model_attempted": receipt.get("model_attempted", "UNKNOWN")}
                if total is not None:
                    used += total
                benchmark.write(root / f"completion-{len(attempts):02d}.json", attempts[-1])
                print(f"DONE {stage} {task_id} {arm} status={attempts[-1]['status']} tokens={total}", flush=True)
                receipts.append(receipt)
                if total is None:
                    stop = "provider usage unknown; cannot guarantee cumulative budget"
                    break
                if used >= soft_total:
                    stop = "cumulative soft budget reached"
                    break
            if stop:
                break
            if pair_gate is not None or stage == "E2":
                passed, reason = (pair_gate or gate)(*receipts)
                filename = f"{stage}-{task_id}-gate.json" if pair_gate else "e2-gate.json"
                benchmark.write(root / filename, {"proceed": passed, "reason": reason})
                if not passed:
                    stop = reason
                    break
            elif any(row.get("isolation", {}).get("status") != "PASS" for row in receipts):
                stop = "isolation failure; stop expansion"
                break
    except BaseException as error:
        stop = f"campaign interrupted: {type(error).__name__}"
        raise
    finally:
        benchmark.write(root / "campaign-summary.json", {"attempts": attempts, "known_actual_tokens": used,
                           "unknown_usage": sum(row.get("actual_tokens") is None for row in attempts),
                           "stop_reason": stop, "planned": planned, "not_started": planned-len(attempts)})
    return attempts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--history", type=Path, required=True)
    parser.add_argument("--key-dir", type=Path, required=True)
    parser.add_argument("--model", default="gpt-6.2-sol")
    parser.add_argument("--effort", default="medium")
    args = parser.parse_args()
    run(args.root, json.loads(args.catalog.read_text()), json.loads(args.history.read_text())["rows"],
        args.key_dir, args.model, args.effort)


if __name__ == "__main__":
    main()
