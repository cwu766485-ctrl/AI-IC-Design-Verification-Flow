"""Normalize private campaign manifests for the descriptive statistics engine."""
import argparse
from pathlib import Path

from runtime.campaign_evaluator import benchmark
from runtime.campaign_statistics import METRICS, UNKNOWN, summarize, summarize_by_budget
from runtime.semantic_score import join_judgments


def collect(roots, review_batches=(), rubric=None):
    judgments = {}
    for batch in review_batches:
        mapping = benchmark.read(Path(str(batch) + "-mapping.json"))
        for review in join_judgments(mapping, batch, Path(str(batch) + "-judgments"), rubric):
            if review["status"] == "REVIEWED":
                diagnosis = str(Path(review["diagnosis"]).resolve())
                if diagnosis in judgments:
                    raise ValueError("duplicate semantic review")
                judgments[diagnosis] = review["judgments"]

    rows = []
    for root in roots:
        root = Path(root).resolve()
        plan = benchmark.read(root / "plan.json")
        tasks = {task["challenge_id"]: task for task in benchmark.read(root / "tasks.json")}
        for planned in plan["trials"]:
            task = tasks[planned["challenge_id"]]
            private = root / f"{planned['challenge_id']}-r{planned['repeat']}" / f"private-{planned['arm'].lower()}"
            manifest = private / "experiment.json"
            actual = benchmark.read(manifest) if manifest.is_file() else {}
            for recorded, expected in (("model_identifier", "model"), ("reasoning_effort", "reasoning_effort"),
                                       ("budget", "budget"), ("packet_sha256", "packet_sha256")):
                if recorded in actual and actual[recorded] != planned[expected]:
                    raise ValueError("manifest differs from plan")
            if benchmark.sha(task["config"]) != planned["regression_plan_sha256"]:
                raise ValueError("regression plan changed")
            if actual.get("returned_hashes"):
                benchmark.check_tree(private / "returned", actual["returned_hashes"])
            evaluation_path = private / "evaluation.json"
            evaluation = benchmark.read(evaluation_path) if evaluation_path.is_file() else {}
            review_path = private / "repair-review.json"
            review = benchmark.read(review_path) if review_path.is_file() else {}
            if review and benchmark.sha(evaluation_path) != review["evaluation_sha256"]:
                raise ValueError("repair review input changed")
            strict = evaluation.get("score", {}).get("criteria", {})
            diagnosis = str(private / "returned/diagnosis.json")
            semantic = judgments.get(diagnosis, {})
            patch = private / "returned/candidate.diff"
            patch_status = "PRESENT" if patch.is_file() else "ABSENT" if actual.get("status") == "PASS" else UNKNOWN
            status = actual.get("status", "NOT_RUN")
            row = {**planned, "cohort": root.name, "independent_execution": status,
                   "model_identifier": actual.get("model_identifier", UNKNOWN),
                   "session_id": actual.get("session_id", UNKNOWN),
                   "isolation_status": actual.get("isolation", {}).get("status", UNKNOWN),
                   "reproduction": "PASS" if any(stage["status"] == "PASS" for stage in actual.get("stages", [])) else UNKNOWN,
                   "candidate_patch": patch_status,
                   "regression_outcome": evaluation.get("status", "NOT_RUN"),
                   "verified_repair": review.get("decision", "FAIL" if evaluation.get("status") == "FAIL" or patch_status == "ABSENT" else UNKNOWN),
                   "validation_mode": evaluation.get("cache", UNKNOWN),
                   "stage_count": evaluation.get("stage_count", 0),
                   "first_failure_cycle_accuracy": UNKNOWN,
                   **{name: actual.get(name, UNKNOWN) for name in METRICS}}
            for field, source, semantic_field in (("root_cause", "root_cause_class", "root_cause"),
                                                   ("module", "primary_module", "module_localization"),
                                                   ("signal", "primary_signal", "signal_localization")):
                row["strict_" + field] = ("PASS" if strict[source] else "FAIL") if source in strict else UNKNOWN
                row["semantic_" + field] = semantic.get(semantic_field, UNKNOWN)
            rows.append(row)
    return {"rows": rows, **summarize(rows), "budget_strata": summarize_by_budget(rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--review-batch", action="append", type=Path, default=[])
    parser.add_argument("--rubric", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.review_batch and args.rubric is None:
        parser.error("--rubric required for reviewed diagnoses")
    project = Path(__file__).resolve().parents[1]
    if args.output.resolve().is_relative_to(project):
        parser.error("detailed result records must stay outside Git workspace")
    benchmark.write(args.output, collect(args.roots, args.review_batch, args.rubric))


if __name__ == "__main__":
    main()
