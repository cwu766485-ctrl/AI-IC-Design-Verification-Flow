"""Descriptive matched statistics at the distinct-defect level."""
from collections import defaultdict
from math import comb
from statistics import median, mean

UNKNOWN = "UNKNOWN"
METRICS = ("input_tokens", "output_tokens", "tool_calls", "simulation_count",
           "wall_clock_seconds", "eda_runtime_seconds")


def ratio(values, expected="PASS"):
    """Keep unknown outcomes in the denominator and report them explicitly."""
    return {"numerator": sum(value == expected for value in values),
            "denominator": len(values),
            "unknown": sum(value in (None, UNKNOWN, "NOT_RUN", "BLOCKED") for value in values)}


def matched_pairs(rows):
    groups = defaultdict(list)
    session_ids = set()
    for row in rows:
        session = row.get("session_id")
        if session and session != UNKNOWN:
            if session in session_ids:
                raise ValueError("duplicate independent session")
            session_ids.add(session)
        groups[(row["cohort"], row["challenge_id"], row["repeat"])].append(row)
    result = []
    identity = ("model_identifier", "reasoning_effort", "budget",
                "packet_sha256", "regression_plan_sha256")
    for (cohort, task, repeat), group in sorted(groups.items()):
        arms = {r["arm"]: r for r in group}
        if len(group) != 2 or set(arms) != {"A", "B"}:
            result.append({"cohort": cohort, "task": task, "repeat": repeat,
                           "status": "NOT_COMPARABLE", "reason": "missing or duplicate arm"})
            continue
        a, b = arms["A"], arms["B"]
        row = {"cohort": cohort, "task": task, "repeat": repeat, "origin": a["origin"]}
        if (a.get("origin") != b.get("origin") or
                any(a.get(k, UNKNOWN) == UNKNOWN or a.get(k) != b.get(k) for k in identity) or
                any(x.get("session_id") in (None, "", UNKNOWN) for x in (a, b)) or
                any(x.get("independent_execution") != "PASS" or x.get("isolation_status") != "PASS"
                    for x in (a, b)) or
                any(type(x.get(m)) not in (int, float) for x in (a, b) for m in METRICS)):
            row.update(status="NOT_COMPARABLE", reason="budget, identity or execution gate")
        else:
            row.update(status="PASS",
                       deltas={m: b[m] - a[m] for m in METRICS},
                       outcomes={arm: {k: x.get(k, UNKNOWN) for k in (
                           "semantic_root_cause", "strict_root_cause", "semantic_module",
                           "semantic_signal", "strict_module", "strict_signal",
                           "first_failure_cycle_accuracy", "candidate_patch",
                           "verified_repair", "regression_outcome")} for arm, x in arms.items()})
        result.append(row)
    return result


def sign_test(values):
    """Two-sided exact sign test; zero differences are ties, not observations."""
    positive = sum(x > 0 for x in values)
    negative = sum(x < 0 for x in values)
    n = positive + negative
    if not n:
        return UNKNOWN
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(positive, negative) + 1)) / 2**n)


def summarize(rows):
    pairs = matched_pairs(rows)
    strata = {}
    for cohort in sorted({r["cohort"] for r in rows}):
        cohort_rows = [r for r in rows if r["cohort"] == cohort]
        for origin in sorted({r["origin"] for r in cohort_rows}):
            subset = [r for r in cohort_rows if r["origin"] == origin]
            valid = [r for r in subset if r.get("independent_execution") == "PASS"]
            accepted = [p for p in pairs if p["cohort"] == cohort and p.get("origin") == origin
                        and p["status"] == "PASS"]
            defect_means = {}
            for metric in METRICS:
                by_task = defaultdict(list)
                for pair in accepted:
                    by_task[pair["task"]].append(pair["deltas"][metric])
                defect_means[metric] = {task: mean(v) for task, v in by_task.items()}
            strata[f"{cohort}/{origin}"] = {
                "planned_or_attempted_runs": len(subset), "qualified_runs": len(valid),
                "matched_pairs": len(accepted),
                "distinct_matched_defects": len({p["task"] for p in accepted}),
                "per_arm": {arm: {
                    "reproduction_all": ratio([r.get("reproduction") for r in subset if r["arm"] == arm]),
                    "strict_root_cause": ratio([r.get("strict_root_cause") for r in valid if r["arm"] == arm]),
                    "semantic_root_cause": ratio([r.get("semantic_root_cause") for r in valid if r["arm"] == arm]),
                    "semantic_module": ratio([r.get("semantic_module") for r in valid if r["arm"] == arm]),
                    "semantic_signal": ratio([r.get("semantic_signal") for r in valid if r["arm"] == arm]),
                    "strict_module": ratio([r.get("strict_module") for r in valid if r["arm"] == arm]),
                    "strict_signal": ratio([r.get("strict_signal") for r in valid if r["arm"] == arm]),
                    "patch_generation": ratio([r.get("candidate_patch") for r in valid if r["arm"] == arm], "PRESENT"),
                    "first_failure_cycle_accuracy": ratio([r.get("first_failure_cycle_accuracy") for r in valid if r["arm"] == arm]),
                    "verified_repair": ratio([r.get("verified_repair") for r in valid if r["arm"] == arm]),
                    "regression_outcome": ratio([r.get("regression_outcome") for r in valid if r["arm"] == arm])
                } for arm in ("A", "B")},
                "defect_level_deltas": {m: {
                    "per_defect_mean_B_minus_A": v,
                    "median_B_minus_A": median(v.values()) if v else UNKNOWN,
                    "two_sided_sign_p": sign_test(list(v.values()))
                } for m, v in defect_means.items()},
                "cost_per_verified_fix": UNKNOWN}
    return {"pairs": pairs, "strata": strata}


def summarize_by_budget(rows):
    """Pool cohorts sharing a model, effort and budget without losing pair identity."""
    import json

    pooled = []
    for row in rows:
        identity = {key: row.get(key, UNKNOWN) for key in ("model_identifier", "reasoning_effort", "budget")}
        pooled.append({**row, "cohort": json.dumps(identity, sort_keys=True),
                       "repeat": f"{row['cohort']}:{row['repeat']}"})
    return summarize(pooled)


def main():
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rows", type=Path, help="Private normalized campaign records as a JSON array")
    parser.add_argument("--by-budget", action="store_true")
    args = parser.parse_args()
    aggregate = summarize_by_budget if args.by_budget else summarize
    print(json.dumps(aggregate(json.loads(args.rows.read_text())), indent=2))


if __name__ == "__main__":
    main()
