"""Sequential, one-use C/D efficiency campaign. Requires a separate owner grant."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

from runtime import phase9
from runtime.campaign_evaluator import benchmark, evaluate_pair_arm
from runtime.phase16f import canonical_sha
from runtime.phase17 import read, sha, trial_gate
from runtime.telemetry import Budget
from tools.phase17_audit import delivery, replay_events
from tools.phase17_cd import (REGISTRATION, REPO, check_response, confirm_registration,
                              expected_queries, stage_config, task_list)
from tools.efficient.launch import CLIENT, PROMPT
from tools.efficient.preflight import source

RESERVES = {"task03": 1089423, "task02": 2884535, "task06": 770684}


def required(root, preflight, commit):
    return {"campaign": str(root.resolve()), "authorization": "APPROVED",
            "protocol": "phase17-efficiency-01", "registration": REGISTRATION,
            "commit": commit, "preflight_sha256": sha(preflight),
            "max_attempts": 6, "soft_total_tokens": 9489284, "split": "development",
            "tasks": list(RESERVES), "reserves": RESERVES, "arms": ["C", "D"],
            "stop_on_failed_pair": True}


def verify_probe(preflight, tasks, plan, generation, commit):
    if (preflight["registration"] != REGISTRATION or preflight["model_sessions"] != 0
            or preflight["source"] != source() or preflight["commit"] != commit
            or preflight["prompt"] != canonical_sha(PROMPT)):
        raise ValueError("unbound implementation or preflight")
    for t, row in zip(tasks, preflight["results"], strict=True):
        name = t["challenge_id"]
        expected = [q["reply_sha256"] for q in expected_queries(t, plan, generation)]
        if (row["task"] != name or row["packet"] != t["packet_sha256"]
                or row["config"] != plan["development_analysis_config_sha256"][name]
                or row["client"] != sha(CLIENT)
                or row["hardware"]["ranking_sha256"] != plan["candidate_ranking_sha256"][name]
                or row["hardware"]["e5_queries"] != expected or row["hardware"]["initial_sha256"] != expected[0]
                or row["basic"]["ranking_sha256"] != canonical_sha([])):
            raise ValueError("wrong control, rank or frozen packet")
        for mode in ("basic", "hardware"):
            stamp = row[mode]
            if (not 0 < stamp["brief_bytes"] <= 12000 or not stamp["brief_sha256"]
                    or any(stamp[k] != stamp["gateway"][k] for k in ("ranking_sha256", "initial_sha256"))):
                raise ValueError("gateway or delivery changed")


def audit(pair, arm, record, row, plan, stage):
    mode = {"C": "basic", "D": "hardware"}[arm]
    private = pair / ("private-" + arm.lower())
    fields = dict(arm=arm, hardware_config_sha256=row["config"], packet_sha256=row["packet"],
                  model_identifier=plan["model"], reasoning_effort=plan["effort"],
                  budget=stage["matched_budget"], hardware_client_sha256=row["client"],
                  evidence_mode=mode, artifact_integrity="PASS")
    if any(record.get(k) != v for k, v in fields.items()):
        raise ValueError("changed trial or artifact")
    for name in ("events.jsonl", "launch.json", "hardware-queries.json", "profile.json", "isolation.json"):
        if sha(private / name) != record[name + "_sha256"]:
            raise ValueError("tampered receipt")
    replay_events(private / "events.jsonl", record)
    launch = read(private / "launch.json")
    prompt = private / "prompt.txt"
    if (not prompt.read_text().startswith(PROMPT) or sha(prompt) != launch["prompt_sha256"]
            or not launch["fresh"] or launch["auth_mode"] != "chatgpt"):
        raise ValueError("prompt or authentication mismatch")
    queries = read(private / "hardware-queries.json")
    if (not queries or queries[0]["request"] != {"action":"brief"}
            or check_response(private, queries[0]) != row[mode]["brief_sha256"]):
        raise ValueError("first response not verified")
    delivery(private, pair / ("arm-" + arm.lower()) / "exchange", queries, [])
    perf = read(private / "performance.json")
    if any(perf[k] != row[mode][k] for k in ("ranking_sha256", "initial_sha256")):
        raise ValueError("analysis drift")
    benchmark.check_tree(private / "returned", record["returned_hashes"])
    validations = [read(p) for p in private.glob("public-validation-*/receipt.json")]
    if (len(validations) != 1 or validations[0]["result"]["status"] != "PASS"
            or validations[0]["patch_sha256"] != record["returned_hashes"]["candidate.diff"]
            or record["simulation_count"] != 2):
        raise ValueError("unvalidated or changed patch")
    return {"measurement": sha(private / "experiment.json"), "performance": sha(private / "performance.json"),
            "first_delivery": row[mode]["brief_sha256"], "raw_initial": perf["initial_sha256"]}


def verify_repairs(pair, task, keys):
    # Only enter this barrier after a cost-qualified pair. Failure pairs
    # are evaluated separately after the campaign has stopped.
    def one(arm):
        private = pair / ("private-" + arm.lower())
        result = evaluate_pair_arm(pair, arm, Path(task["config"]), keys / (task["challenge_id"]+".json"),
                                   private / "independent-cache")
        benchmark.write(private / "evaluation.json", result)
        return result["status"] == "PASS" and result["qualified"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        if not all(pool.map(one, ("C", "D"))):
            return False, "independent regression failed"
    print("REVIEW_REQUIRED", task["challenge_id"], flush=True)
    # A reviewer must bind the actual evaluated patch before the next pair.
    deadline = time.monotonic() + 3600
    for arm in ("C", "D"):
        private = pair / ("private-" + arm.lower())
        path = private / "repair-review.json"
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(2)
        if not path.is_file():
            return False, "independent review missing"
        receipt = read(path)
        result = read(private / "evaluation.json")
        expected = {"arm": arm, "decision": "PASS", "evaluation_sha256": sha(private / "evaluation.json"),
                    "candidate_diff_sha256": result["screen"]["candidate_diff_sha256"],
                    "validation_sha256": sha(result["validation_path"]),
                    "config_sha256": task["regression_plan_sha256"]}
        if any(receipt.get(k) != v for k, v in expected.items()):
            return False, "independent repair review failed"
    return True, "paired efficiency and independently verified repairs passed"


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("catalog", "plan", "history", "phase9-results", "offline", "preflight",
                  "approval", "root", "key-dir"):
        parser.add_argument("--" + field, type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    if (root.exists() or any(p.resolve().is_relative_to(REPO)
                             for p in (root, args.approval, args.preflight, args.key_dir))
            or subprocess.check_output(["git", "-C", str(REPO), "status", "--porcelain"])):
        parser.error("fresh private campaign and clean registered checkout required")
    commit = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    plan, stage = confirm_registration(args)
    grant = required(root, args.preflight, commit)
    if (read(args.approval) != grant or stage["tasks"] != list(RESERVES)
            or 2*sum(RESERVES.values()) != grant["soft_total_tokens"]):
        parser.error("not authorized for this campaign")
    preflight = read(args.preflight)
    tasks = task_list(args, stage)
    verify_probe(preflight, tasks, plan, Path(read(args.offline)["generation_dir"]), commit)
    for task in tasks:
        if (not (args.key_dir / (task["challenge_id"] + ".json")).is_file()
                or sha(task["config"]) != task["regression_plan_sha256"]):
            parser.error("incomplete regression setup")
    registration = root.with_name(root.name + "-preregistered")
    registration.mkdir(mode=0o700)
    rows = [stage_config(t, plan, registration) for t in tasks]
    receipt = {**grant, "approval_sha256": sha(args.approval), "model": plan["model"],
               "effort": plan["effort"], "budget": stage["matched_budget"], "gate": plan["gate"],
               "source": source(), "bound": preflight["results"]}
    benchmark.write(registration / "receipt.json", receipt)
    with args.approval.with_suffix(".consumed").open("x") as stream:
        stream.write(sha(registration / "receipt.json"))
    pending = iter((row, arm) for row in preflight["results"] for arm in ("C","D"))
    pairs = iter(zip(rows, preflight["results"], strict=True))
    sessions = set()

    def dispatch(command, **kwargs):
        row, arm = next(pending)
        pair = root / (row["task"]+"-r1")
        private = pair / ("private-" + arm.lower())
        if (command[:3] != [sys.executable, "-m", "runtime.agent_launcher"]
                or command[command.index("--private")+1] != str(private)
                or command[command.index("--arm")+1] != arm or source() != preflight["source"]
                or subprocess.check_output(["git", "-C", str(REPO), "status", "--porcelain"])):
            raise ValueError("unregistered launch")
        if arm == "C":
            benchmark.write(pair / "delivery.json", row)
        if read(pair / "delivery.json") != row:
            raise ValueError("changed delivery plan")
        benchmark.write(pair / (private.name + ".ticket"),
                        {"argv": canonical_sha(command[3:]), "launcher": sha(CLIENT.with_name("launch.py"))})
        return subprocess.run([*command[:2], "tools.efficient.launch", *command[3:]], **kwargs)

    def bound_efficiency_gate(control, hardware):
        task, row = next(pairs)
        pair = root / (row["task"]+"-r1")
        passed, reason = trial_gate(control, hardware)
        try:
            binding = {}
            for arm, record in (("C",control),("D",hardware)):
                if record["session_id"] in sessions:
                    raise ValueError("duplicate session")
                sessions.add(record["session_id"])
                binding[arm] = audit(pair, arm, record, row, plan, stage)
            benchmark.write(pair / "binding.json", binding)
            if passed:
                return verify_repairs(pair, task, args.key_dir)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            return False, f"{reason} / verification failed: {error}"
        return False, reason

    with patch.object(phase9, "subprocess", SimpleNamespace(run=dispatch, STDOUT=subprocess.STDOUT)):
        phase9.run(root, rows, read(args.history)["rows"], args.key_dir, plan["model"], plan["effort"],
                   schedule=[("CD", name, ("C", "D")) for name in stage["tasks"]],
                   matched=Budget(**stage["matched_budget"]), soft_total=grant["soft_total_tokens"],
                   max_attempts=grant["max_attempts"], split=stage["split"], reserve_by_task=RESERVES,
                   design=plan["design"], pair_gate=bound_efficiency_gate)


if __name__ == "__main__":
    main()
