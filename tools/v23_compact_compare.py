"""Freeze paired candidates from compact-v1 B and D runs."""

import argparse
import csv
import hashlib
import json
import time
from pathlib import Path

from tools.axis_repair_arms import mix
from tools.ibex_prefetch_experiment import BENCH, FILES, rule_proposals, select_arm
from tools.v23_baseline import CASE, LIMIT
from tools.v23_experiment_report import evaluator


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs_match(receipt, arm, baseline, run):
    if receipt["arm"] != arm or receipt["profile"] != "compact-v1" or receipt["case"] != CASE:
        raise ValueError(f"incompatible {arm} receipt")
    if receipt["budget"] != vars(LIMIT):
        raise ValueError(f"incompatible {arm} budget")
    bundle = run / arm / "session/agent/bundle/input"
    hashes = {name: file_sha(baseline / "public" / name) for name in FILES}
    if hashes != {name: file_sha(bundle / name) for name in FILES} or file_sha(bundle / "bench.sv") != file_sha(BENCH):
        raise ValueError(f"public input digest mismatch for {arm}")
    return {**hashes, "bench.sv": file_sha(BENCH), "issue.md": file_sha(bundle / "issue.md")}


def hybrid(baseline, paired, out):
    out.mkdir()
    session = paired["session"]
    result = {"case": CASE, "arm": "C", "profile": "compact-v1", "budget": vars(LIMIT),
              "model_session": session, "usage_inherited_from": "B",
              "status": "NOT_RUN", "selection": None}
    if session["status"] == "ELIGIBLE" and paired["selection_status"] == "ELIGIBLE":
        public = baseline / "public"
        sources = {name: (public / name).read_text() for name in FILES}
        rules = json.loads((baseline / "rule-source.json").read_text())["rule_candidates"]
        rule_seconds = json.loads((baseline / "selection.json").read_text())["rule_source_seconds"]
        proposals = [(row["origin"], row["edits"]) for row in paired["selection"]["attempts"]]
        start = time.monotonic()
        rule_probes = 2
        gateway = session["public_tool_simulations"]
        chosen = select_arm(public, sources, out / "selection",
                            mix(list(rule_proposals(rules)), proposals),
                            probe_budget=LIMIT.simulations - gateway - rule_probes)
        seconds = time.monotonic() - start
        status = "ELIGIBLE"
        if session["wall_seconds"] + rule_seconds + seconds > LIMIT.wall_seconds:
            status = "OVER_BUDGET"
            chosen["selected"] = None
            (out / "selection/patches.jsonl").unlink(missing_ok=True)
        result.update({"status": status, "selection": chosen,
                       "historical_frozen_rules_reused": True, "rule_generation_seconds_charged": rule_seconds,
                       "selection_wall_seconds": round(seconds, 6),
                       "public_validation_attempts": sum("probe" in row for row in chosen["attempts"]),
                       "rule_source_simulations": rule_probes, "gateway_simulations": gateway})
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")


def report(run, out):
    out.mkdir(parents=True, exist_ok=True)
    inputs = json.loads((run / "paired-inputs.json").read_text())
    rows = []
    names = ["A", "B", "C", "D"]
    if (run / "E" / "result.json").exists():
        names.extend(("E", "E-v19"))
    for name in names:
        receipt = json.loads((run / name / "result.json").read_text())
        selection = receipt["selection"] or {}
        selected = selection.get("selected")
        if selected is not None:
            patch = json.loads((run / name / "selection/patches.jsonl").read_text())["fix_patch"]
            if hashlib.sha256(patch.encode()).hexdigest() != selected["sha256"]:
                raise ValueError(f"sealed patch digest mismatch for {name}")
        session = receipt["session"] if "session" in receipt else receipt["model_session"]
        stages = session.get("model_stages", [])
        public = receipt.get("public_simulations")
        if public is None and "public_validation_attempts" in receipt:
            public = sum(receipt.get(k, 0) for k in ("public_validation_attempts", "checker_simulations",
                                                    "rule_source_simulations", "gateway_simulations"))
        row = {
            "arm": name, "status": receipt.get("selection_status", receipt.get("status")),
            "independent_evaluation": evaluator(run, name),
            "usage_inherited_from": {"C": "B", "E": "D", "E-v19": "D"}.get(name),
            "tokens": session.get("tokens"), "model_sessions": session.get("model_sessions"),
            "cached_input_tokens": sum(stage["cached_input_tokens"] for stage in stages)
            if stages and all(type(stage["cached_input_tokens"]) is int for stage in stages) else None,
            "public_validation_events": public, "checker_simulations": receipt.get("checker_simulations"),
            "model_wall_seconds": session.get("wall_seconds"),
            "selection_wall_seconds": receipt.get("selection_wall_seconds"),
            "rule_generation_seconds_charged": receipt.get("rule_generation_seconds_charged"),
            "selected_sha256": selected["sha256"] if selected else None,
        }
        rows.append({**row, "model_stages": stages, "candidate_attempts": selection.get("attempts", [])})
    (out / "comparison.json").write_text(json.dumps({
        "case": CASE, "cohort": "seen-development", "profile": "compact-v1",
        "budget": vars(LIMIT), "paired_inputs": inputs, "arms": rows,
    }, indent=2) + "\n")
    columns = [key for key in rows[0] if key not in {"model_stages", "candidate_attempts"}]
    with (out / "comparison.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--with-v24", action="store_true", help="Also run paired E arms on the V2.4 branch")
    parser.add_argument("--report", type=Path, help="Export completed receipts in place of candidate selection")
    args = parser.parse_args()
    baseline, run = args.baseline.resolve(), args.run.resolve()
    if args.report:
        report(run, args.report.resolve())
        return
    receipts = {name: json.loads((run / name / "result.json").read_text()) for name in ("B", "D")}
    inputs = {name: inputs_match(receipt, name, baseline, run) for name, receipt in receipts.items()}
    if inputs["B"] != inputs["D"]:
        raise ValueError("paired B and D used different public inputs")
    (run / "paired-inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")
    hybrid(baseline, receipts["B"], run / "C")
    if args.with_v24:
        from tools.v24_full_arm import run as full_arm

        full_arm(baseline, run / "D", run / "E", "iverilog", False)
        full_arm(baseline, run / "D", run / "E-v19", "iverilog", True)


if __name__ == "__main__":
    main()
