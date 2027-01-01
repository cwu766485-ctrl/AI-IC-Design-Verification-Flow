"""Run V2.4 admission on an eligible structured V2.3 model stream."""

import argparse
import hashlib
import json
import time
from pathlib import Path

from tools.axis_repair_arms import mix
from tools.ibex_prefetch_experiment import BENCH, FILES, rule_proposals, select_arm
from tools.v23_baseline import CASE, LIMIT
from tools.v24_checker_replay import ibex_checks, ibex_inspect


def run(baseline, structured, out, simulator, include_v19):
    out.mkdir()
    stream = json.loads((structured / "result.json").read_text())
    if stream["case"] != CASE or stream["arm"] != "D":
        raise ValueError("full arm requires the paired V2.3 D model stream")
    session = stream["session"]
    result = {"case": CASE, "arm": "E", "v19_enabled": include_v19,
              "structured_receipt": structured.name, "budget": vars(LIMIT),
              "model_session": session, "status": "NOT_RUN", "selection": None}
    if stream["budget"] != vars(LIMIT):
        raise ValueError("structured run used a different registered budget")
    if session["status"] != "ELIGIBLE" or stream.get("selection_status", "ELIGIBLE") != "ELIGIBLE":
        result["reason"] = "Structured model stream is ineligible under the registered budget."
    else:
        public = baseline / "public"
        sources = {name: (public / name).read_text() for name in FILES}
        if "inputs" in stream:
            hashes = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in sources.items()}
            if (stream["inputs"]["rtl_sha256"] != hashes or stream["inputs"]["public_bench_sha256"]
                    != hashlib.sha256(BENCH.read_bytes()).hexdigest()):
                raise ValueError("structured run used different public RTL or simulation bench")
        proposals = [(row["origin"], row["edits"]) for row in stream["selection"]["attempts"]]
        gateway = session["public_tool_simulations"]
        rule_simulations, rule_seconds = 0, 0
        if include_v19:
            rules = json.loads((baseline / "rule-source.json").read_text())["rule_candidates"]
            proposals = mix(list(rule_proposals(rules)), proposals)
            rule_simulations = 2
            rule_seconds = json.loads((baseline / "selection.json").read_text())["rule_source_seconds"]
        start = time.monotonic()
        before = ibex_inspect(public)

        def checker(rtl, directory, _digest):
            return ibex_checks(directory, public, rtl, simulator, before)

        selected = select_arm(public, sources, out / "selection", proposals, checker=checker,
                              probe_budget=LIMIT.simulations - gateway - rule_simulations)
        seconds = time.monotonic() - start
        status = "ELIGIBLE"
        if session["wall_seconds"] + rule_seconds + seconds > LIMIT.wall_seconds:
            (out / "selection/patches.jsonl").unlink(missing_ok=True)
            selected["selected"] = None
            status = "OVER_BUDGET"
        result.update({"status": status, "selection": selected, "selection_wall_seconds": round(seconds, 6),
                       "public_validation_attempts": sum("probe" in row for row in selected["attempts"]),
                       "checker_simulations": sum(row.get("semantic_checker", {}).get("simulations", 0)
                                                  for row in selected["attempts"]),
                       "rule_generation_seconds_charged": rule_seconds,
                       "rule_source_simulations": rule_simulations, "gateway_simulations": gateway})
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--structured", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--simulator", choices=("iverilog", "vcs"), default="iverilog")
    parser.add_argument("--include-v19", action="store_true")
    args = parser.parse_args()
    run(args.baseline.resolve(), args.structured.resolve(), args.out.resolve(), args.simulator, args.include_v19)


if __name__ == "__main__":
    main()
