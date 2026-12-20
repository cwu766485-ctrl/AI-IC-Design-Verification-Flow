"""Read-only A/D registration and synthetic arithmetic. No receipt or launch API."""
import json
from fractions import Fraction
from math import isfinite

from runtime.phase17 import trial_gate
from tools.phase18_verdict import GOALS
from tools.v12.plan import LIMITS

STAGES = {"25.2": ("task03", "task02", "task06"),
          "26.1": tuple(f"sealed-{i}" for i in range(1, 10))}
MODEL, EFFORT = "gpt-6.2-sol", "medium"
BUDGET = dict(total_tokens=500_000, **LIMITS)
PAIR_MINIMUM = dict(input_tokens=20, uncached_input_tokens=25, tool_calls=0,
                    end_to_end_wall_seconds=0)
STAGE_MINIMUM = {k: round(100 * v) for k, v in GOALS.items()}
METRICS = (*GOALS, "output_tokens", "cached_input_tokens", "total_tokens", "simulation_count")


def plan():
    """Record gates from V1.2 §9–10 without allocating or requesting sessions."""
    return {
        "schema": "v13-advantage-plan-only", "plan_only": True, "launch_available": False,
        "sessions_authorized": 0, "approved_tokens": 0, "actual_sessions": 0, "heldout_opened": 0,
        "status": "NOT_RUN", "actual_cost_currency": "UNKNOWN", "advantage_demonstrated": False,
        "source": "docs/v1.2/research-task.md, sections 9 and 10",
        "arms": {"A": "Native Codex interface without AICFlow skills or evidence collector",
                 "D": "Same Codex with frozen AICFlow hardware evidence"},
        "model": MODEL, "effort": EFFORT, "per_arm_limits": BUDGET.copy(),
        "pair_minimum_reduction_percent": PAIR_MINIMUM.copy(),
        "stage_minimum_reduction_percent": STAGE_MINIMUM.copy(),
        "repair": "No decline in budget-qualified verified repair rate. Require a verified repair.",
        "development": {"stage": "25.2", "pairs": len(STAGES["25.2"]),
                        "requires": "Offline gates, fresh preflight and completed 25.1 C/D"},
        "heldout": {"stage": "26.1", "pairs": len(STAGES["26.1"]),
                    "requires": "Completed 25.1–25.6 and independent approval"},
        "conditions": [
            "Freeze method, packet, prompt, model, budgets and regression before a separate new grant.",
            "Use independent clean sessions and caches. Stop after any failed pair. Never retry.",
            "Require trusted provider usage, reproduction, patch binding, precise citations, independent regression and review.",
            "Report each stage separately using all attempts and ratios of sums. Missing data cannot pass.",
            "Synthetic gates and historical runs never qualify a real A/D comparison.",
        ],
    }


def _measure(row):
    for field in ("input_tokens", "output_tokens", "cached_input_tokens", "tool_calls", "simulation_count"):
        if type(row.get(field)) is not int or row[field] < 0:
            raise ValueError("invalid fixture count")
    wall = row.get("end_to_end_wall_seconds")
    if type(wall) not in (int, float) or not isfinite(wall) or wall < 0:
        raise ValueError("invalid fixture wall time")
    uncached = row["input_tokens"] - row["cached_input_tokens"]
    if uncached < 0:
        raise ValueError("invalid fixture cache count")
    return dict(row, uncached_input_tokens=uncached, total_tokens=row["input_tokens"] + row["output_tokens"])


def _eligible(row):
    return (all(row[k] <= limit for k, limit in BUDGET.items())
            and row.get("model_identifier") == MODEL and row.get("reasoning_effort") == EFFORT
            and row.get("status") == row.get("independent_execution") == "PASS"
            and row.get("isolation", {}).get("status") == row.get("artifact_integrity") == "PASS"
            and row.get("model_attempted") is True and not row.get("budget_violation")
            and row.get("citation") == "PASS" and row.get("early_stopped") is False
            and any(s.get("status") == "PASS" for s in row.get("stages", [])))


def _repair(row):
    return (_eligible(row) and row.get("review") == row.get("independent_regression") == "PASS"
            and row.get("submitted_status") == row.get("repair_status") == "PATCH_SUBMITTED"
            and bool(row.get("candidate_sha256")) and row["candidate_sha256"] == row.get("validated_sha256"))


def _reductions(a, d):
    return {k: 1 - d[k] / a[k] if a[k] else None for k in GOALS}


def assess(pairs=(), *, stage="25.2"):
    """Calculate diagnostics for explicit synthetic pairs only. No success path for real claims."""
    tasks = STAGES[stage]
    result = {"stage": stage, "status": "NOT_RUN", "advantage_demonstrated": False,
              "actual_cost_currency": "UNKNOWN", "synthetic": None}
    if not pairs:
        return result
    sessions, rows, accepted = set(), {"A": [], "D": []}, []
    for index, pair in enumerate(pairs):
        if index >= len(tasks) or len(pair) != 2:
            raise ValueError("unexpected pair count")
        a, d = pair
        for arm, row in zip(("A", "D"), pair):
            if (row.get("fixture") is not True or row.get("stage") != stage
                    or row.get("task") != tasks[index] or row.get("arm") != arm):
                raise ValueError("require ordered same-stage synthetic A/D pair")
            session = row.get("session_id")
            if not session or session == "UNKNOWN" or session in sessions:
                raise ValueError("invalid or reused session")
            sessions.add(session)
            rows[arm].append(_measure(row))
        if not a.get("packet_sha256") or a["packet_sha256"] != d.get("packet_sha256"):
            raise ValueError("packet mismatch")
        left, right = rows["A"][-1], rows["D"][-1]
        passed = (_repair(left) and _repair(right) and trial_gate(a, d)[0]
                  and all(right[k] * 100 <= left[k] * (100 - pct) for k, pct in PAIR_MINIMUM.items()))
        accepted.append(passed)
    summaries = {}
    for arm, attempts in rows.items():
        count = sum(_repair(r) for r in attempts)
        costs = {k: sum(Fraction(str(r[k])) for r in attempts) for k in METRICS}
        summaries[arm] = {"repairs": count, "attempts": len(attempts), "totals": costs,
                          "per_repair": {k: float(v / count) if count else None for k, v in costs.items()}}
    a, d = summaries["A"], summaries["D"]
    ratios = _reductions(a["totals"], d["totals"])
    met = (len(accepted) == len(tasks) and all(accepted) and d["repairs"] >= a["repairs"] > 0
           and all(ratios[k] is not None and ratios[k] * 100 >= v for k, v in STAGE_MINIMUM.items()))
    for arm in summaries.values():
        arm["totals"] = {k: int(v) if v.denominator == 1 else float(v) for k, v in arm["totals"].items()}
    result["synthetic"] = {"thresholds_met": met, "pairs_passed": accepted, "by_arm": summaries,
                           "continued_after_failure": not all(accepted[:-1]),
                           "reductions": {k: float(v) if v is not None else None for k, v in ratios.items()}}
    return result


if __name__ == "__main__":
    print(json.dumps(plan(), indent=2))
