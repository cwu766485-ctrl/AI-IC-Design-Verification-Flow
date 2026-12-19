"""One approved Phase 17 C/D trial. Never upgrades the historical plan itself."""

import argparse
import json
import os
from pathlib import Path
import subprocess

from runtime.phase9 import run
from runtime.phase17 import read, sha, trial_gate
from runtime.telemetry import Budget
from tools.phase17_cd import (
    REGISTRATION, REPO, check_response, confirm_registration, expected_queries,
    stage_config, task_list,
)


def check_approval(args, stage):
    # The project owner's explicit grant is recorded once, outside the checkout.
    # No CLI overrides for the arm, order, model, reserve, gate or task count.
    required = {
        "registration": REGISTRATION, "authorization": "APPROVED",
        "stage": "CD", "split": "development", "tasks": stage["tasks"],
        "arms": ["C", "D"], "max_attempts": stage["planned_attempts"],
        "soft_total_tokens": 2 * sum(stage["reserves"].values()),
        "stop_on_failed_pair": True,
        "preflight_sha256": sha(args.preflight),
        "campaign": str(args.root.resolve()),
    }
    if (read(args.approval) != required or required["max_attempts"] != 6
            or required["soft_total_tokens"] != 9_485_384):
        raise ValueError("missing or inconsistent explicit C/D authorization")
    return required


def verify_probe(preflight, plan, tasks, generation):
    if (preflight["registration"] != REGISTRATION or preflight["model_sessions"] != 0
            or preflight["preflight_sha256"] != sha(REPO / "tools/phase17_cd.py")):
        raise ValueError("unbound preflight")
    for row, task in zip(preflight["results"], tasks, strict=True):
        name = task["challenge_id"]
        if (row["task"] != name or len(row["C"]) != 2
                or row["analysis_config_sha256"] != plan["development_analysis_config_sha256"][name]
                or row["ranking_sha256"] != plan["candidate_ranking_sha256"][name]
                or row["D"] != [q["reply_sha256"] for q in expected_queries(task, plan, generation)]):
            raise ValueError("unverified C/D configuration or evidence replay")


def audit_arm(root, task, arm, record, probe, plan, stage):
    name = task["challenge_id"]
    expected = dict(arm=arm, hardware_config_sha256=task["hardware_config_sha256"],
                    packet_sha256=task["packet_sha256"], model_identifier=plan["model"],
                    reasoning_effort=plan["effort"], budget=stage["matched_budget"],
                    evidence_mode={"C": "basic", "D": "hardware"}[arm])
    if any(record.get(k) != v for k, v in expected.items()):
        raise ValueError("trial arm or frozen runtime differs")
    private = root / (name + "-r1") / ("private-" + arm.lower())
    path = private / "hardware-queries.json"
    if sha(path) != record["hardware-queries.json_sha256"]:
        raise ValueError("query history changed")
    queries = read(path)
    if queries and queries[0]["request"] in (
        {"action": "investigate"}, {"action": "investigate", "budget": 12000}
    ):
        if check_response(private, queries[0]) != probe[arm][0]:
            raise ValueError("first investigate reply differs from preflight")
        return "MATCH"
    return "NOT_OBSERVED"


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("catalog", "plan", "history", "phase9-results", "offline",
                  "preflight", "approval", "root", "key-dir"):
        parser.add_argument("--" + field, type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    if (root.exists() or any(p.resolve().is_relative_to(REPO)
                             for p in (root, args.approval, args.preflight, args.key_dir))):
        parser.error("need private inputs and a fresh external campaign")
    if subprocess.check_output(["git", "-C", str(REPO), "status", "--porcelain"]):
        parser.error("commit trial code before dispatch")
    plan, stage = confirm_registration(args)
    approval = check_approval(args, stage)
    preflight = read(args.preflight)
    tasks = task_list(args, stage)
    verify_probe(preflight, plan, tasks, Path(read(args.offline)["generation_dir"]))
    for task in tasks:
        name = task["challenge_id"]
        if (not (args.key_dir / (name + ".json")).is_file()
                or sha(task["config"]) != task["regression_plan_sha256"]):
            parser.error("incomplete evaluation or regression setup")
    registration = root.with_name(root.name + "-preregistered")
    registration.mkdir(mode=0o700)
    rows = [stage_config(t, plan, registration) for t in tasks]
    receipt = {**approval, "approval_sha256": sha(args.approval),
               "driver_sha256": sha(__file__), "stage_config": stage,
               "source_commit": subprocess.check_output(
                   ["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip(),
               "runtime_policy": plan["runtime_policy"], "model": plan["model"],
               "effort": plan["effort"], "gate": plan["gate"], "bound": preflight["results"]}
    with (registration / "receipt.json").open("x") as stream:
        json.dump(receipt, stream, indent=2)
    # Atomically consume this grant before the first possible model attempt.
    with args.approval.with_suffix(".consumed").open("x") as stream:
        stream.write(sha(registration / "receipt.json"))
    pairs = iter(zip(rows, preflight["results"], strict=True))

    def registered_pair_gate(control, hardware):
        task, probe = next(pairs)
        try:
            observed = {arm: audit_arm(root, task, arm, record, probe, plan, stage)
                        for arm, record in (("C", control), ("D", hardware))}
            if control.get("session_id") == hardware.get("session_id"):
                raise ValueError("session independence not verified")
            with (root / (task["challenge_id"] + "-binding.json")).open("x") as stream:
                json.dump(observed, stream)
        except (KeyError, ValueError, OSError, TypeError) as exc:
            return False, "C/D integrity failure: " + str(exc)
        return trial_gate(control, hardware)

    run(root, rows, read(args.history)["rows"], args.key_dir, plan["model"], plan["effort"],
        schedule=[("CD", name, ("C", "D")) for name in stage["tasks"]],
        matched=Budget(**stage["matched_budget"]), soft_total=approval["soft_total_tokens"],
        max_attempts=approval["max_attempts"], split=stage["split"],
        reserve_by_task=stage["reserves"], design=plan["design"], pair_gate=registered_pair_gate)


if __name__ == "__main__":
    main()
