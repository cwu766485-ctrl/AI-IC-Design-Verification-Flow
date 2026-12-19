"""Run one authorized stage. Failure or an incomplete audit closes the path to later stages."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

from runtime import phase9
from runtime.campaign_evaluator import benchmark, evaluate_pair_arm
from runtime.diagnosis import validate_details
from runtime.phase16f import canonical_sha
from runtime.phase17 import read, sha, trial_gate
from runtime.telemetry import Budget
from tools.efficient import trial as previous
from tools.final_trial.launch import CLIENT, COMMON, PROMPT, build
from tools.final_trial.preflight import source, verify
from tools.phase17_audit import replay_events
from tools.phase17_cd import REGISTRATION, REPO, confirm_registration, stage_config, task_list
from tools.phase18_verdict import campaign, require, review_status

PROTOCOL = "phase17-final-trial-01"


def authorized_stage(root, plan, path, preflight, commit, stage_id):
    # The approval is external. Neither this module nor the probe issues it.
    grant = read(path)
    stages = plan["stages"]
    limits = {"first_pair": (2, 2178846), "CD": (6, 9489284), "all": (54, 108857334)}
    scope = grant.get("scope")
    require(scope in limits, "no approved scope")
    attempts, tokens = limits[scope]
    expected = {"authorization": "APPROVED", "protocol": PROTOCOL, "registration": REGISTRATION,
                "root": str(root), "scope": scope, "commit": commit, "preflight_sha256": sha(preflight),
                "max_attempts": attempts, "soft_total_tokens": tokens, "stop_on_failed_pair": True}
    require(grant == expected, "approval does not match this protocol")
    allowed = stages if scope == "all" else stages[:1]
    require(stage_id in [s["id"] for s in allowed], "stage outside approved scope")
    consumed = path.with_suffix(".consumed")
    sessions = set()
    for stage in allowed:
        if stage["id"] == stage_id:
            reserves = previous.RESERVES if stage["split"] == "development" else stage["reserves"]
            # Keep the full registered denominator even under a single-pair
            # authorization. phase9 stops before the first unapproved attempt.
            selected = stage["tasks"][:1] if scope == "first_pair" else stage["tasks"]
            count = len(selected) * len(stage["arms"])
            amount = sum(reserves[k] for k in selected) * len(stage["arms"])
            require(count <= attempts and amount <= tokens, "approval exhausted")
            return stage, dict(protocol=PROTOCOL, authorization="APPROVED", registration=REGISTRATION,
                               campaign=str(root / stage_id), commit=commit, approval_sha256=sha(path),
                               preflight_sha256=sha(preflight), stop_on_failed_pair=True, reserves=reserves,
                               max_attempts=count, soft_total_tokens=amount), sessions
        require(consumed.read_text() == sha(path), "missing original spend receipt")
        prior = read(root / (stage["id"] + "-preregistered") / "receipt.json")
        require(prior["approval_sha256"] == sha(path) and prior["commit"] == commit
                and prior["preflight_sha256"] == sha(preflight), "mixed protocol or authorization")
        audited = campaign(root / stage["id"], plan, sessions)
        require(audited["status"] == "PASS" and not audited["stopped"] and not audited["unknown_usage"],
                "prior phase failed or lacks complete trusted results")
        tokens -= audited["known_tokens"]
        attempts -= audited["attempts"]


def blind_inputs(args, stage, plan, directory):
    """Called only after all six earlier stages passed. No labels, fitting or selection."""
    catalog = {r["challenge_id"]: r for r in read(args.catalog) if r["split"] == "heldout"}
    require(sorted(catalog) == stage["tasks"], "blind split mismatch")
    rows, stamps = [], []
    for name in stage["tasks"]:
        task = catalog[name]
        packet = Path(task["source_trial"]) / "packet"
        require(sha(task["hardware_config"]) == task["hardware_config_sha256"]
                and sha(packet / "challenge.json") == task["packet_sha256"], "blind input mismatch")
        cfg = {**read(task["hardware_config"]), **plan["runtime_policy"]}
        path = directory / (name + ".json")
        with path.open("x") as out:
            json.dump(cfg, out, sort_keys=True, separators=(",", ":"))
        path.chmod(0o400)
        require(sha(path) == canonical_sha(cfg), "noncanonical public config")
        rows.append({**task, "hardware_config": str(path), "hardware_config_sha256": sha(path)})
        view = build(packet, cfg, directory / (name + "-cache"), "hardware")
        stamps.append({"task": name, "packet": task["packet_sha256"], "config": sha(path), "client": sha(CLIENT),
                       "hardware": {"ranking_sha256": canonical_sha(view.debug.ranking),
                                    "initial_sha256": canonical_sha(view.first),
                                    "brief_sha256": canonical_sha(view.query({"action": "brief"}))}})
    return rows, stamps


def independent(pair, task, keys, arms):
    def one(arm):
        private = pair / ("private-" + arm.lower())
        result = evaluate_pair_arm(pair, arm, Path(task["config"]), keys / (task["challenge_id"] + ".json"),
                                   private / "independent-cache")
        benchmark.write(private / "evaluation.json", result)
        return result["status"] == "PASS" and result["qualified"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        if not all(list(pool.map(one, arms))):
            return False, "independent regression failed"
    print("REVIEW_REQUIRED", pair.name, flush=True)
    deadline = time.monotonic() + 3600
    for arm in arms:
        private = pair / ("private-" + arm.lower())
        while not (private / "repair-review.json").exists() and time.monotonic() < deadline:
            time.sleep(2)
        if review_status(private, task, read(private / "experiment.json")) != "PASS":
            return False, "independent review incomplete or failed"
    return True, "efficiency and independent repairs passed"


def check_arm(pair, arm, record, row, plan, stage, sessions):
    private = pair / ("private-" + arm.lower())
    require(record["session_id"] not in sessions and record["session_id"] not in ("", "UNKNOWN", None),
            "missing or duplicate session")
    sessions.add(record["session_id"])
    if arm in ("C", "D"):
        workspace = pair / ("arm-" + arm.lower())
        require(sha(workspace / "common_client.py") == sha(COMMON)
                and sha(workspace / "aicflow") == sha(CLIENT), "changed client")
        with patch.object(previous, "PROMPT", PROMPT):
            bound = previous.audit(pair, arm, record, row, plan, stage)
    else:
        require(record["arm"] == arm and record["packet_sha256"] == row["packet"]
                and record["budget"] == stage["matched_budget"] and record["model_identifier"] == plan["model"]
                and record["reasoning_effort"] == plan["effort"] and record["artifact_integrity"] == "PASS",
                "manual control drift")
        replay_events(private / "events.jsonl", record)
        benchmark.check_tree(private / "returned", record["returned_hashes"])
        bound = {"measurement": sha(private / "experiment.json")}
    validate_details(read(private / "returned/diagnosis.json")["diagnosis_details"], pair / "trial/packet")
    return bound


def run_stage(args, plan, stage, grant, rows, stamps, sessions, frozen):
    root = Path(grant["campaign"])
    arms = tuple(stage["arms"])
    pending = iter((row, arm) for row in stamps for arm in arms)
    pairs = iter(zip(rows, stamps, strict=True))

    def dispatch(command, **kwargs):
        row, arm = next(pending)
        pair = root / (row["task"] + "-r1")
        private = pair / ("private-" + arm.lower())
        require(command[:3] == [sys.executable, "-m", "runtime.agent_launcher"]
                and command[command.index("--private") + 1] == str(private)
                and command[command.index("--arm") + 1] == arm
                and checkout() == grant["commit"] and source() == frozen["source"]
                and sha(args.approval) == grant["approval_sha256"]
                and sha(args.preflight) == grant["preflight_sha256"], "unregistered dispatch")
        if arm == arms[0]:
            benchmark.write(pair / "delivery.json", row)
        require(read(pair / "delivery.json") == row, "delivery drift")
        if arm in ("C", "D"):
            benchmark.write(pair / (private.name + ".ticket"),
                            {"argv": canonical_sha(command[3:]), "launcher": sha(CLIENT.with_name("launch.py")),
                             "client": sha(CLIENT), "common": sha(COMMON)})
            command = [*command[:2], "tools.final_trial.launch", *command[3:]]
        return subprocess.run(command, **kwargs)

    def bound_gate(left, right):
        task, row = next(pairs)
        pair = root / (row["task"] + "-r1")
        passed, reason = trial_gate(left, right)
        try:
            bindings = {arm: check_arm(pair, arm, rec, row, plan, stage, sessions)
                        for arm, rec in zip(arms, (left, right), strict=True)}
            benchmark.write(pair / "binding.json", bindings)
            if passed:
                return independent(pair, task, args.key_dir, arms)
        except (OSError, TypeError, KeyError, ValueError, RuntimeError) as error:
            return False, "receipt or repair verification failed: " + type(error).__name__
        return False, reason

    with patch.object(phase9, "subprocess", SimpleNamespace(run=dispatch, STDOUT=subprocess.STDOUT)):
        phase9.run(root, rows, read(args.history)["rows"], args.key_dir, plan["model"], plan["effort"],
                   schedule=[(stage["id"], name, arms) for name in stage["tasks"]],
                   matched=Budget(**stage["matched_budget"]), soft_total=grant["soft_total_tokens"],
                   max_attempts=grant["max_attempts"], split=stage["split"], reserve_by_task=grant["reserves"],
                   design=plan["design"], pair_gate=bound_gate)


def checkout():
    require(not subprocess.check_output(["git", "-C", str(REPO), "status", "--porcelain"]), "dirty checkout")
    return subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("catalog", "plan", "history", "phase9-results", "offline", "preflight",
                  "approval", "root", "key-dir"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--stage", default="CD")
    args = parser.parse_args()
    require(all(not p.resolve().is_relative_to(REPO) for p in vars(args).values() if isinstance(p, Path)),
            "private inputs and results required")
    root = args.root.resolve()
    commit = checkout()
    plan, cd = confirm_registration(args)
    stage, grant, sessions = authorized_stage(root, plan, args.approval, args.preflight, commit, args.stage)
    frozen = read(args.preflight)
    tasks = task_list(args, cd)
    verify(frozen, tasks, plan, Path(read(args.offline)["generation_dir"]), commit)
    if args.stage == "CD":
        require(not root.exists(), "new campaign required")
        with args.approval.with_suffix(".consumed").open("x") as out:
            out.write(sha(args.approval))
        root.mkdir(mode=0o700)
    directory = root / (stage["id"] + "-preregistered")
    directory.mkdir(mode=0o700)
    if stage["split"] == "development":
        require(stage["tasks"] == cd["tasks"], "wrong development order")
        rows = [stage_config(task, plan, directory) for task in tasks]
        stamps = frozen["results"]
    else:
        rows, stamps = blind_inputs(args, stage, plan, directory)
    for task in rows:
        require((args.key_dir / (task["challenge_id"] + ".json")).is_file()
                and sha(task["config"]) == task["regression_plan_sha256"], "regression setup missing")
    benchmark.write(directory / "receipt.json", {**grant, "model": plan["model"], "effort": plan["effort"],
                    "budget": stage["matched_budget"], "gate": plan["gate"], "source": source(), "bound": stamps,
                    "arms": stage["arms"], "tasks": stage["tasks"], "split": stage["split"]})
    run_stage(args, plan, stage, grant, rows, stamps, sessions, frozen)


if __name__ == "__main__":
    main()
