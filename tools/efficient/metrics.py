"""Read-only, sanitized all-attempt comparison of two Phase 17 C/D campaigns.

Tool-output bytes are local observations, separate from provider output tokens.
The original pair gate and the research efficiency targets are reported separately.
"""
import argparse
import json
import math
from pathlib import Path
import re

from runtime.phase17 import read, sha, trial_gate

UNKNOWN = "UNKNOWN"
TARGETS = {"input_tokens": 40, "uncached_input_tokens": 25, "tool_calls": 30,
           "end_to_end_wall_seconds": 20}
METRICS = ("input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens",
           "total_tokens", "tool_calls", "observed_output_bytes", "unknown_output_tools",
           "simulation_count", "eda_runtime_seconds", "hardware_analysis_seconds",
           "wall_clock_seconds", "end_to_end_wall_seconds")


def _number(x):
    return type(x) in (int, float) and math.isfinite(x) and x >= 0


def _count(x):
    return x if type(x) is int and x >= 0 else UNKNOWN


def _status(value):
    return value if value in ("PASS", "FAIL", "BLOCKED", "NOT_RUN") else UNKNOWN


def _repair(private, arm, record):
    """Count only a trusted regression and review bound to this returned patch."""
    evaluation = private / "evaluation.json"
    review = private / "repair-review.json"
    result = read(evaluation) if evaluation.is_file() else {}
    regression = _status(result.get("status", "NOT_RUN"))
    if not review.is_file():
        return regression, "FAIL" if regression == "FAIL" else "NOT_RUN"
    receipt = read(review)
    patch = record.get("returned_hashes", {}).get("candidate.diff")
    screen = result.get("screen", {})
    if (regression != "PASS" or receipt.get("arm") != arm
            or receipt.get("evaluation_sha256") != sha(evaluation)
            or not patch or patch != screen.get("candidate_diff_sha256")
            or receipt.get("candidate_diff_sha256") != patch
            or not result.get("validation_sha256")
            or receipt.get("validation_sha256") != result["validation_sha256"]
            or receipt.get("decision") not in ("PASS", "FAIL")):
        raise ValueError("independent review does not match the evaluated submission")
    return regression, receipt["decision"]


def _attempt(root, attempt, sessions):
    name, arm = attempt["task"], attempt["arm"]
    if arm not in ("C", "D") or not re.fullmatch(r"task[0-9]+", name):
        raise ValueError("expected a numbered C/D development task")
    private = root / (name + "-r1") / ("private-" + arm.lower())
    if not private.resolve().is_relative_to(root):
        raise ValueError("campaign arm outside root")
    path = private / "experiment.json"
    record = read(path) if path.is_file() else {}
    if record and record.get("arm") != arm:
        raise ValueError("arm/receipt mismatch")
    session = record.get("session_id")
    if session and session != UNKNOWN:
        if session in sessions:
            raise ValueError("reused session")
        sessions.add(session)
    metrics = {}
    for key in METRICS:
        value = record.get(key)
        metrics[key] = (value if _number(value) else UNKNOWN) if key.endswith("_seconds") else _count(value)
    inp, cached, out = (metrics[k] for k in ("input_tokens", "cached_input_tokens", "output_tokens"))
    if _number(inp) and _number(cached) and cached > inp:
        raise ValueError("cached input exceeds gross input")
    metrics["uncached_input_tokens"] = inp - cached if UNKNOWN not in (inp, cached) else UNKNOWN
    total = inp + out if UNKNOWN not in (inp, out) else UNKNOWN
    charged = _count(attempt.get("actual_tokens"))
    if UNKNOWN not in (total, charged) and total != charged:
        raise ValueError("campaign and receipt usage disagree")
    metrics["total_tokens"] = total if total != UNKNOWN else charged
    profile = private / "profile.json"
    if profile.is_file():
        if sha(profile) != record.get("profile.json_sha256"):
            raise ValueError("profile digest mismatch")
        data = read(profile)
        metrics["observed_output_bytes"] = _count(data["totals_observed"].get("output_bytes"))
        metrics["unknown_output_tools"] = _count(data.get("unknown_output_tools"))
    # The legacy field times gateway construction. Async runs measure full
    # cold analysis in a separate worker within end-to-end elapsed time.
    performance = private / "performance.json"
    if record.get("analysis_breakdown", {}).get("execution") == "overlap":
        elapsed = read(performance).get("analysis_seconds") if performance.is_file() else None
        metrics["hardware_analysis_seconds"] = elapsed if _number(elapsed) else UNKNOWN
    regression, verified = _repair(private, arm, record)
    attempted = record.get("model_attempted", attempt.get("model_attempted"))
    row = {"task": name, "arm": arm, "model_attempted": attempted if type(attempted) is bool else UNKNOWN,
           "status": _status(record.get("status", attempt.get("status"))),
           "patch_submitted": record.get("submitted_status") == "PATCH_SUBMITTED" if record else UNKNOWN,
           "regression": regression, "verified_repair": verified, **metrics}
    return row, record


def _aggregate(rows):
    # A partial sum is not an all-attempt total. Keep known spend separately.
    totals = {}
    for key in METRICS:
        values = [row[key] for row in rows]
        totals[key] = sum(values) if values and UNKNOWN not in values else UNKNOWN
    verified = [row for row in rows if row["verified_repair"] == "PASS"]
    qualified = sum(row["status"] == "PASS" for row in verified)

    def unit_cost(n):
        return {k: v / n if n and _number(v) else UNKNOWN for k, v in totals.items()}

    return {"attempts": len(rows), "qualified": sum(row["status"] == "PASS" for row in rows),
            "known_total_tokens": sum(row["total_tokens"] for row in rows if _number(row["total_tokens"])),
            "verified": len(verified), "qualified_verified": qualified,
            "verification_missing": sum(row["verified_repair"] == "NOT_RUN" for row in rows),
            "totals": totals, "cost_per_confirmed_repair": unit_cost(len(verified)),
            "cost_per_qualified_confirmed_repair": unit_cost(qualified)}


def _comparison(control, treatment):
    reductions = {}
    for key in METRICS:
        a, b = control[key], treatment[key]
        reductions[key] = 1 - b / a if _number(a) and a > 0 and _number(b) else UNKNOWN
    targets = {k: ("UNKNOWN" if reductions[k] == UNKNOWN else
                   "PASS" if treatment[k] * 100 <= control[k] * (100 - percent) else "FAIL")
               for k, percent in TARGETS.items()}
    return {"reduction": reductions, "targets": targets,
            "efficiency_only": "FAIL" if "FAIL" in targets.values() else
                               UNKNOWN if UNKNOWN in targets.values() else "PASS"}


def _campaign(path, sessions):
    root = Path(path).resolve()
    summary = read(root / "campaign-summary.json")
    rows, receipts = [], {}
    for attempt in summary["attempts"]:
        row, record = _attempt(root, attempt, sessions)
        uid = (row["task"], row["arm"])
        if uid in receipts:
            raise ValueError("ambiguous repeated task/arm directory")
        rows.append(row)
        receipts[uid] = record
    indexed = {(r["task"], r["arm"]): r for r in rows}
    pairs = []
    for name in dict.fromkeys(r["task"] for r in rows):
        c, d = (receipts.get((name, arm)) for arm in "CD")
        pair = {"task": name, "trial_gate": "NOT_RUN"}
        if c and d:
            try:
                passed, reason = trial_gate(c, d)
            except (KeyError, TypeError):
                passed, reason = False, "incomplete paired telemetry"
            pair.update(trial_gate="PASS" if passed else "FAIL", reason=reason)
            pair.update(_comparison(indexed[name, "C"], indexed[name, "D"]))
        pairs.append(pair)
    per_arm = {a: _aggregate([r for r in rows if r["arm"] == a]) for a in "CD"}
    return {"rows": rows, "pairs": pairs, "per_arm": per_arm, "all_attempts": _aggregate(rows)}


def compare(old, new):
    sessions = set()
    before, after = (_campaign(path, sessions) for path in (old, new))
    index = {(r["task"], r["arm"]): r for r in before["rows"]}
    contrasts = []
    for row in after["rows"]:
        uid = row["task"], row["arm"]
        if uid in index:
            contrasts.append({"task": uid[0], "arm": uid[1], **_comparison(index[uid], row)})
    return {"old": before, "new": after, "new_vs_old_matched": contrasts,
            "target_reduction_percent": TARGETS,
            "scope": "All attempts including failures. Ratios use matching task and arm. "
                     "Efficiency alone does not establish repair non-regression. "
                     "Unit costs divide recorded spend by confirmed repairs only."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("old", "new"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(compare(args.old, args.new), indent=2, allow_nan=False)
    if args.output:
        with args.output.open("x") as stream:
            stream.write(result + "\n")
    else:
        print(result)


if __name__ == "__main__":
    main()
