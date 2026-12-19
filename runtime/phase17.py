"""Plan and gate real model experiments for the second V1.1 round.

Planning consumes no model quota. Launch requires a passing frozen offline
report and explicitly registered new campaign limits.
"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from runtime.phase9 import gate as phase9_gate, reserve, run, usage
from runtime.telemetry import Budget

MODEL = "gpt-6.2-sol"
EFFORT = "medium"


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def offline_gate(summary, ranking_mode=None):
    rows = summary["tasks"]
    if (
        len(rows) != 6
        or len({row["task"] for row in rows}) != 6
        or summary.get("heldout_evaluated") != 0
    ):
        raise ValueError("offline gate requires six development tasks and no heldout scoring")
    mode = ranking_mode or summary.get("candidate_policy", {}).get("ranking_mode", "R5")
    if mode not in {f"R{i}" for i in range(12)}:
        raise ValueError("invalid ranking mode")
    return {
        "top5": sum(row["methods"][mode]["top_5"] for row in rows) >= 4,
        "mrr": sum(row["methods"][mode]["reciprocal_rank"] for row in rows) / 6 >= 0.40,
        "recall": sum(row["methods"][mode]["relevant_rtl_recall"] for row in rows) / 6 >= 0.70,
        "log_compression": next(
            row["compression"]["compression_ratio"] for row in rows if row["task"] == "task02"
        )
        >= 0.95,
        "exact_citations": all(row["citation_failures"] == 0 for row in rows),
    }


def verify_frozen_files(directory, hashes):
    for name, expected in hashes.items():
        path = directory / name
        if not path.resolve().is_relative_to(directory.resolve()) or sha(path) != expected:
            raise ValueError("frozen artifact digest mismatch")


def verify_phase16g(catalog_path, offline_path, summary, freeze):
    if summary.get("schema") == "phase16Q":
        from runtime.localization.transaction_contrast import POLICY
    elif summary.get("schema") == "phase16L":
        from runtime.localization.evidence_guided import POLICY
    else:
        from runtime.localization.advanced_ranking import POLICY
    from runtime.phase16f import canonical_sha, code_hashes

    directory = offline_path.parent
    verify_frozen_files(directory, freeze["sha256"])
    if summary.get("schema") == "phase16Q":
        directory = Path(summary["generation_dir"]).resolve()
    generation_path = directory / "generation-freeze.json"
    if sha(generation_path) != summary["generation_freeze_sha256"]:
        raise ValueError("generation/evaluation binding mismatch")
    generation = read(generation_path)
    if summary["candidate_policy"] != POLICY or generation["policy"] != POLICY:
        raise ValueError("candidate policy differs from preregistration")
    if generation["catalog_sha256"] != sha(catalog_path):
        raise ValueError("catalog changed after ranking generation")
    verify_frozen_files(directory, generation["sha256"])
    repo = Path(__file__).resolve().parents[1]
    # The plan-only gate was added after the offline run. All actual runtime
    # analysis, graph, evidence and evaluator code must retain exact bytes.
    analysis_hashes = {
        name: value for name, value in generation["code_hashes"].items() if name != "runtime/phase17.py"
    }
    if analysis_hashes != {
        name: value for name, value in code_hashes().items() if name != "runtime/phase17.py"
    }:
        raise ValueError("analysis implementation differs from frozen evaluation")
    verify_frozen_files(repo, analysis_hashes)
    tasks = {t["challenge_id"]: t for t in read(catalog_path) if t["split"] == "development"}
    rows = {r["task"]: r for r in summary["tasks"]}
    if set(tasks) != set(generation["tasks"]) or set(tasks) != set(rows) or len(tasks) != 6:
        raise ValueError("candidate must cover exactly the sealed development split")
    if set(generation["sha256"]) != {f"{name}.json" for name in tasks}:
        raise ValueError("incomplete ranking artifact seal")
    configurations = {}
    candidate_ranks = {}
    for name, task in tasks.items():
        source = Path(task["hardware_config"])
        if sha(source) != task["hardware_config_sha256"]:
            raise ValueError("sealed source configuration changed")
        expected = canonical_sha({**read(source), **POLICY})
        raw = read(directory / f"{name}.json")
        if (
            raw["policy"] != POLICY
            or raw["analysis_config_sha256"] != expected
            or rows[name]["analysis_config_sha256"] != expected
            or raw["packet_sha256"] != task["packet_sha256"]
        ):
            raise ValueError("evaluated and runtime configuration mismatch")
        mode = POLICY["ranking_mode"]
        ranking = raw["rankings"][mode]
        baseline = raw["rankings"]["R5"]

        def identities(values):
            return {(r["path"], r["start_line"], r["end_line"]) for r in values}

        if (
            len(ranking) != len(baseline)
            or len(identities(ranking)) != len(ranking)
            or identities(ranking) != identities(baseline)
        ):
            raise ValueError("candidate ranking differs from frozen pool")
        if rows[name]["methods"][mode]["candidate_pool_size"] != len(ranking):
            raise ValueError("candidate metric denominator mismatch")
        candidate_ranks[name] = canonical_sha(ranking)
        configurations[name] = expected
    if offline_gate(summary) != summary["gate"]:
        raise ValueError("candidate gate summary inconsistent")
    return {
        "ranking_mode": POLICY["ranking_mode"],
        "evidence_mode": POLICY["evidence_mode"],
        "runtime_policy": POLICY,
        "development_analysis_config_sha256": configurations,
        "ranking_artifact_sha256": generation["sha256"],
        "candidate_ranking_sha256": candidate_ranks,
        "generation_freeze_sha256": sha(generation_path),
        "analysis_code_sha256": analysis_hashes,
        "original_R5_gate": offline_gate(summary, "R5"),
        "plan_only": True,
    }


def trial_gate(control, hardware):
    passed, reason = phase9_gate(control, hardware)
    if not passed:
        return False, reason
    a, b = control, hardware
    if a.get("status") != "PASS" or b.get("status") != "PASS":
        return False, "trial pair exceeded qualification or did not complete"
    fields = ("input_tokens", "cached_input_tokens", "tool_calls", "end_to_end_wall_seconds")
    if any(type(row.get(key)) not in (int, float) for row in (a, b) for key in fields):
        return False, "missing paired efficiency telemetry"
    if (
        not 0 <= a["cached_input_tokens"] <= a["input_tokens"]
        or not 0 <= b["cached_input_tokens"] <= b["input_tokens"]
    ):
        return False, "invalid cached input telemetry"
    ua = a["input_tokens"] - a["cached_input_tokens"]
    ub = b["input_tokens"] - b["cached_input_tokens"]
    if (
        b["input_tokens"] > a["input_tokens"] * 0.8
        or ua <= 0
        or ub > ua * 0.75
        or b["tool_calls"] > a["tool_calls"]
        or b["end_to_end_wall_seconds"] > a["end_to_end_wall_seconds"]
    ):
        return False, "trial efficiency gate not met"
    return True, "paired trial efficiency gate met; independent repair evaluation still required"


def make_plan(catalog_path, history_path, offline_path, phase9_path):
    catalog = read(catalog_path)
    history = read(history_path)["rows"]
    offline = read(offline_path)
    phase9 = read(phase9_path)
    # Include newer failed/over-budget attempts in the reserve, not just V1.0.
    history = [
        *history,
        *[
            {**row, "challenge_id": row["task"]}
            for row in phase9["rows"]
            if row.get("model_attempted") is not False
        ],
    ]
    freeze = read(offline_path.parent / "freeze.json")
    if freeze["sha256"].get(offline_path.name) != sha(offline_path):
        raise ValueError("offline summary is not frozen")
    if offline.get("schema") not in {None,"phase16G","phase16L","phase16Q"}:
        raise ValueError("unknown offline schema")
    binding = (
        verify_phase16g(catalog_path, offline_path, offline, freeze)
        if offline.get("schema") in {"phase16G", "phase16L", "phase16Q"}
        else {"ranking_mode": "R5", "plan_only": False}
    )
    checks = offline_gate(offline)
    dev = ["task03", "task02", "task06"]
    projects = {row["challenge_id"]: row for row in catalog}
    heldout = sorted(row["challenge_id"] for row in catalog if row["split"] == "heldout")
    if len(heldout) != 9 or any(projects[task]["split"] != "development" for task in dev):
        raise ValueError("registered development/heldout split differs")
    history_totals = [usage(row) for row in history]
    if not history_totals or any(value is None for value in history_totals):
        raise ValueError("historical reserve requires complete usage")
    worst = max(history_totals)
    stages = []
    for name, arms, tokens, tasks, split in [
        ("CD", ("C", "D"), 500000, dev, "development"),
        ("AD", ("A", "D"), 500000, dev, "development"),
        ("BD", ("B", "D"), 500000, dev, "development"),
        ("budget100K", ("C", "D"), 100000, dev, "development"),
        ("budget250K", ("C", "D"), 250000, dev, "development"),
        ("budget1M", ("C", "D"), 1000000, dev, "development"),
        ("heldout", ("A", "D"), 500000, heldout, "heldout"),
    ]:
        reserves = {task: reserve(history, task) if split == "development" else worst for task in tasks}
        stages.append(
            {
                "id": name,
                "arms": list(arms),
                "tasks": tasks,
                "split": split,
                "matched_budget": vars(Budget(tokens, 50, 2, 600)),
                "reserves": reserves,
                "planned_attempts": 2 * len(tasks),
                "first_pair_reserve": 2 * reserves[tasks[0]],
                "status": "WAITING_BUDGET_APPROVAL" if all(checks.values()) else "BLOCKED_OFFLINE_GATE",
            }
        )
    return {
        "design": "phase17-four-arm",
        **binding,
        "model": MODEL,
        "effort": EFFORT,
        "gate": checks,
        "eligible": all(checks.values()),
        "catalog_sha256": sha(catalog_path),
        "history_sha256": sha(history_path),
        "offline_sha256": sha(offline_path),
        "phase9_results_sha256": sha(phase9_path),
        "rank_evaluation_commit": freeze["commit"],
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "stages": stages,
        "approved_tokens": 0,
        "actual_model_sessions": 0,
        "budget_enforcement": "post_turn_soft_qualification; conservative sequential historical reserve",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "launch"])
    for name in ("catalog", "history", "offline", "phase9-results", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--stage")
    parser.add_argument("--key-dir", type=Path)
    parser.add_argument("--approved-total", type=int)
    parser.add_argument("--approved-attempts", type=int)
    args = parser.parse_args()
    plan = make_plan(args.catalog, args.history, args.offline, args.phase9_results)
    if args.action == "plan":
        with args.output.open("x") as stream:
            json.dump(plan, stream, indent=2)
        print(
            json.dumps(
                {
                    "eligible": plan["eligible"],
                    "gate": plan["gate"],
                    "stages": [(s["id"], s["status"]) for s in plan["stages"]],
                }
            )
        )
        return
    if not plan["eligible"]:
        parser.error("Phase 16 numerical gate failed; no model launched")
    if plan.get("plan_only"):
        parser.error("Offline registration is plan-only; no model launched")
    if (
        not args.key_dir
        or not args.stage
        or not args.approved_total
        or not args.approved_attempts
        or args.approved_total <= 0
        or args.approved_attempts <= 0
    ):
        parser.error("new explicit campaign token/attempt approval and stage required")
    if subprocess.check_output(["git", "status", "--porcelain"], text=True).strip():
        parser.error("commit experiment implementation before launch")
    stage = next((s for s in plan["stages"] if s["id"] == args.stage), None)
    if stage is None:
        parser.error("unknown stage")
    if args.approved_total < stage["first_pair_reserve"] or args.approved_attempts < 2:
        parser.error("approved limits cannot reserve first pair")
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("campaign must stay outside repository")
    if args.output.exists():
        parser.error("use a fresh private experiment directory")
    plan.update(
        approved_tokens=args.approved_total,
        approved_attempts=args.approved_attempts,
        approved_stage=args.stage,
    )
    receipt = args.output.with_name(args.output.name + "-preregistered.json")
    with receipt.open("x") as stream:
        json.dump(plan, stream, indent=2)
    schedule = [(stage["id"], task, tuple(stage["arms"])) for task in stage["tasks"]]
    run(
        args.output,
        read(args.catalog),
        read(args.history)["rows"],
        args.key_dir,
        MODEL,
        EFFORT,
        schedule=schedule,
        matched=Budget(**stage["matched_budget"]),
        soft_total=args.approved_total,
        max_attempts=min(args.approved_attempts, stage["planned_attempts"]),
        split=stage["split"],
        reserve_by_task=stage["reserves"],
        design=plan["design"],
        pair_gate=trial_gate,
    )


if __name__ == "__main__":
    main()
