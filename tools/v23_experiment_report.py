"""Normalize V2.3 Ibex development runs into experiment JSON and CSV."""

import argparse
import csv
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

from runtime.model_adapter import codex_version, discover_codex
from runtime.orchestration import EXECUTOR, PLANNER
from tools.ibex_prefetch_experiment import FILES, IMAGE, apply_edits, rule_proposals
from tools.v23_baseline import CASE, GATEWAY_LIMIT, LIMIT

BUDGET = {**vars(LIMIT), "candidate_slots": 3, "gateway_calls": GATEWAY_LIMIT}


def read(path):
    return json.loads(path.read_text())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def evaluator(run, arm):
    report = run / f"score-{arm}" / "report/final_report.json"
    if not report.exists():
        return "NOT_RUN"
    result = read(report)
    for key, status in (("resolved_ids", "PASS"), ("unresolved_ids", "FUNCTIONAL_FAIL"),
                        ("error_ids", "INFRA_ERROR"), ("incomplete_ids", "INFRA_ERROR")):
        if CASE in result.get(key, []):
            return status
    return "NOT_RUN"


def normalized(run, arm, selection, session, simulations):
    attempts = []
    selected = selection["selected"]
    independent = evaluator(run, arm)
    for index, row in enumerate(selection["attempts"], 1):
        probe = row.get("probe", {}).get("status", "NOT_RUN")
        compilation = "COMPILE_FAIL" if probe == "COMPILE_FAIL" else (
            "PASS" if probe in {"PASS", "FAIL", "BLOCKED"} else "NOT_RUN")
        public = {"FAIL": "FUNCTIONAL_FAIL", "COMPILE_FAIL": "NOT_RUN",
                  "BLOCKED": "INFRA_ERROR"}.get(probe, probe)
        selected_row = bool(selected and selected["slot"] == index)
        attempts.append({"slot": index, "candidate_source": row["origin"],
                         "candidate_hash": row.get("patch_sha256"), "edits": row["edits"],
                         "compilation": compilation, "public_simulation": public,
                         "independent_evaluation": independent if selected_row else "NOT_RUN",
                         "selected": selected_row, "failure_category": row.get("rejected") or (
                             compilation if compilation == "COMPILE_FAIL" else public if public != "PASS"
                             else independent if selected_row and independent != "PASS" else None)})
    stages = session.get("model_stages", [])
    reason = session.get("reason", "")
    status = "OVER_BUDGET" if "TOKEN_BUDGET" in reason else session["status"]
    total = session.get("tokens")
    model_sessions = session.get("model_sessions")
    lower_bound = None
    if total is None and "TOKEN_BUDGET" in reason:
        model_sessions = len(stages) + 1
        lower_bound = LIMIT.tokens + 1 + sum(
            stage[key] for stage in stages for key in ("input_tokens", "output_tokens"))
    if total is None and stages and status == "ELIGIBLE":
        values = [stage.get(key) for stage in stages for key in ("input_tokens", "output_tokens")]
        if all(type(value) is int for value in values):
            total = sum(values)
    if arm in {"A", "B", "C"}:
        owner = "B" if arm == "C" else arm
        gateway = run / f"baseline/session-{owner}/harness"
        selection_dir = run / "baseline" / arm
    else:
        gateway = run / arm / "session/harness"
        selection_dir = run / arm / "selection"
    actual = sum(1 for _ in gateway.glob("request-*/simulation.log"))
    actual += sum(1 for _ in selection_dir.glob("candidate-*/simulation.log"))
    if arm == "C":
        actual += selection.get("rule_source_simulations", 0)
    return {"arm": arm, "status": status, "failure_category": reason or None,
            "model_config": [dict(model=value[0], effort=value[1])
                             for value in ([EXECUTOR] if arm.startswith(("A", "F")) else [PLANNER, EXECUTOR])],
            "model_stages": stages, "token_usage": total,
            "model_sessions": model_sessions, "token_lower_bound": lower_bound,
            "counted_stages": len(stages), "public_simulations": simulations,
            "actual_simulation_runs": actual,
            "model_wall_seconds": session.get("wall_seconds"),
            "rule_generation_seconds": None, "selection_wall_seconds": None,
            "independent_evaluation": independent, "attempts": attempts,
            "selected_hash": selected["sha256"] if selected else None,
            "first_candidate_independent_evaluation": attempts[0]["independent_evaluation"] if attempts else "NOT_RUN",
            "usage_inherited_from": "B" if arm == "C" else None}


def rule_counts(run, public):
    raw = read(run / "baseline/rule-source.json")
    sources = {name: (public / name).read_text() for name in FILES}
    valid, invalid = set(), 0
    duplicates = 0
    for _, edits in rule_proposals(raw["rule_candidates"]):
        try:
            variant = apply_edits(sources, edits)
        except ValueError:
            invalid += 1
            continue
        key = tuple(digest(variant[name]) for name in FILES)
        duplicates += key in valid
        valid.add(key)
    return {"frozen_commit": raw["engine_commit"], "generated": len(raw["rule_candidates"]),
            "unique_applicable": len(valid), "duplicate_applicable": duplicates,
            "inapplicable": invalid, "generation_counts": raw["generation_counts"],
            "inherited_count": raw["inherited_count"]}


def command_version(argv, needle):
    if not shutil.which(argv[0]):
        return None
    result = subprocess.run(argv, capture_output=True, text=True, timeout=20)
    return next((line.strip() for line in (result.stdout + result.stderr).splitlines()
                 if needle in line), None)


def export(run, dataset, out, image_id):
    out.mkdir(parents=True, exist_ok=True)
    baseline = read(run / "baseline/selection.json")
    public = run / "baseline/public"
    row = next(value for line in dataset.read_text().splitlines()
               if (value := json.loads(line))["number"] == 907 and value["repo"] == "ibex")
    arms = []
    for arm, selection in baseline["arms"].items():
        session = baseline["sessions"]["B" if arm == "C" else arm]
        result = normalized(run, arm, selection, session, selection["public_simulations"])
        if arm == "C":
            result["rule_generation_seconds"] = baseline["rule_source_seconds"]
        arms.append(result)
    feedback = {}
    for arm in ("D", "D-repeat", "F0", "F1", "F2", "F2-repeat"):
        receipt = run / arm / "result.json"
        if not receipt.exists():
            continue
        result = read(receipt)
        normalized_row = normalized(run, arm, result["selection"], result["session"], result["public_simulations"])
        normalized_row["initial_public_simulations"] = result["initial_simulations"]
        normalized_row["max_model_stages"] = result["max_model_stages"]
        arms.append(normalized_row)
        feedback[arm] = {"evidence": result["feedback"], "initial_candidate": result["initial_candidate"]}
    if (run / "E/result.json").exists():
        full = read(run / "E/result.json")
        if full["selection"] is None:
            row_e = normalized(run, "E", {"selected": None, "attempts": []},
                               full["model_session"], 0)
        else:
            count = sum(full[key] for key in ("public_validation_attempts", "checker_simulations",
                                              "rule_source_simulations", "gateway_simulations"))
            row_e = normalized(run, "E", full["selection"], full["model_session"], count)
            row_e["actual_simulation_runs"] = None
        row_e.update({"status": full["status"], "failure_category": full.get("reason"),
                      "usage_inherited_from": full["structured_receipt"],
                      "selection_wall_seconds": full.get("selection_wall_seconds")})
        arms.append(row_e)
    manifest = {
        "schema_version": 1, "case_id": CASE, "repository": "lowRISC/ibex", "cohort": "seen-development",
        "rtl_revision": row["base"]["sha"], "image": IMAGE, "image_id": image_id,
        "dataset_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest(),
        "rtl_sha256": {name: hashlib.sha256((public / name).read_bytes()).hexdigest() for name in FILES},
        "prompt_version": "v2.3-r1", "public_issue_sha256": digest(row["problem_statement"]),
        "public_bench_sha256": baseline["bench_sha256"], "simulation_seed": 0, "model_seed": None,
        "simulation_seed_note": "Directed stimulus has no random draws. Codex CLI exposes no run seed here.",
        "tools": {"codex_cli": codex_version(discover_codex()),
                  "iverilog": command_version(["iverilog", "-V"], "Icarus Verilog version"),
                  "vcs": command_version(["vcs", "-ID"], "Compiler version")},
        "budget_limits": BUDGET, "controls": baseline["controls"],
        "rules": rule_counts(run, public), "arms": arms, "feedback": feedback,
        "measurement_notes": [
            "Public qualification and independent scoring are separate from per-arm public budgets.",
            "The registered token limit is enforced after each stage or after summing both model stages.",
            "Reported wall time is model-arm time. Initial selection receipts did not meter candidate selection time.",
        ],
    }
    (out / "experiments.json").write_text(json.dumps(manifest, indent=2) + "\n")
    fields = ["arm", "status", "token_usage", "model_sessions", "counted_stages", "public_simulations",
              "actual_simulation_runs",
              "model_wall_seconds", "rule_generation_seconds", "selected_hash", "independent_evaluation",
              "first_candidate_independent_evaluation", "usage_inherited_from"]
    with (out / "arms.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(arms)
    with (out / "candidates.csv").open("w", newline="") as stream:
        fields = ("arm", "slot", "candidate_source", "candidate_hash", "selected", "compilation",
                  "public_simulation", "independent_evaluation", "failure_category")
        writer = csv.DictWriter(stream, fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows({"arm": arm["arm"], **candidate} for arm in arms for candidate in arm["attempts"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--image-id", required=True)
    args = parser.parse_args()
    export(args.run, args.dataset, args.out, args.image_id)


if __name__ == "__main__":
    main()
