"""Plan matched repeats and summarize only measured independent trial outcomes."""
import argparse
import json

from runtime.telemetry import Budget, UNKNOWN


def plan(tasks, model, effort, budget, repeats=3):
    if type(repeats) is not int or repeats <= 0:
        raise ValueError("repeats must be positive")
    ids = [task["challenge_id"] for task in tasks]
    if len(ids) != len(set(ids)) or any(not name for name in ids):
        raise ValueError("challenge IDs must be unique")
    trial_rows = []
    for task in tasks:
        if task["origin"] not in ("historical", "mutation"):
            raise ValueError("unknown defect origin")
        for repeat in range(1, repeats + 1):
            # Alternate order to reduce systematic warm-cache effects.
            arms = ("A", "B") if repeat % 2 else ("B", "A")
            for arm in arms:
                trial_rows.append({"challenge_id": task["challenge_id"], "origin": task["origin"],
                                   "repeat": repeat, "arm": arm, "model": model,
                                   "reasoning_effort": effort, "budget": vars(budget),
                                   "packet_sha256": task.get("packet_sha256", UNKNOWN),
                                   "regression_plan_sha256": task.get("regression_plan_sha256", UNKNOWN),
                                   "status": "NOT_RUN"})
                if task.get("hardware_config_sha256"):
                    trial_rows[-1]["hardware_config_sha256"] = task["hardware_config_sha256"]
    return {"distinct_tasks": len(tasks), "planned_runs": len(trial_rows),
            "repeats": repeats, "trials": trial_rows}


def summarize(rows):
    """Report denominators explicitly; missing trials do not become successes."""
    actual = [row for row in rows if row.get("independent_execution") == "PASS"]
    if len({row["session_id"] for row in actual}) != len(actual):
        raise ValueError("duplicate independent session")
    def count(field, value):
        answers = [row.get(field, UNKNOWN) for row in actual]
        if not answers or any(answer in (UNKNOWN, "BLOCKED", "NOT_RUN") for answer in answers):
            return UNKNOWN
        return sum(answer == value for answer in answers)
    def measured_sum(field):
        values = [row.get(field, UNKNOWN) for row in actual]
        return (sum(values) if values and all(type(v) in (int, float) and v >= 0 for v in values)
                else UNKNOWN)
    return {"distinct_tasks": len({row["challenge_id"] for row in actual}),
            "independent_runs": len(actual), "attempted_records": len(rows),
            "reproduced": count("reproduction", "PASS"),
            "patches_generated": count("candidate_patch", "PRESENT"),
            "verified_repairs": count("patch_correctness", "PASS"),
            "regression_failed": count("regression_outcome", "FAIL"),
            "input_tokens": measured_sum("input_tokens"),
            "output_tokens": measured_sum("output_tokens"),
            "tool_calls": measured_sum("tool_calls"),
            "simulation_count": measured_sum("simulation_count"),
            "wall_clock_seconds": measured_sum("wall_clock_seconds"),
            "eda_runtime_seconds": measured_sum("eda_runtime_seconds"),
            "cost_per_verified_fix": UNKNOWN}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", required=True, help="JSON array of neutral task IDs and origins")
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", required=True)
    parser.add_argument("--budget", required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    with open(args.tasks) as stream:
        tasks = json.load(stream)
    with open(args.budget) as stream:
        budget = Budget(**json.load(stream))
    print(json.dumps(plan(tasks, args.model, args.effort, budget, args.repeats), indent=2))


if __name__ == "__main__":
    main()
