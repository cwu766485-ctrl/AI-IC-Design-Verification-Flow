"""Paired public FIFO planner cost study on one predeclared synthetic cohort."""

import argparse
import json
import re
import time
from pathlib import Path

from runtime.fifo_plan import load_json, sha256
from runtime.fifo_sim import check_candidate, write_json

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "fifo_public"
CONTROLS = {
    "payload": ("empty ? din : storage[read_ptr]", "din"),
    "full_priority": ("push && (!full || pop)", "push && !full"),
    "empty_priority": ("pop && (!empty || push)", "pop && !empty"),
    "wrap": ("write_ptr == 2'd2 ? 2'd0 : write_ptr + 2'd1", "write_ptr + 2'd1"),
    "reset": ("used <= 0;", "if (!push) used <= 0;"),
}


def cohort(rtl):
    cases = {"reference": rtl}
    for name, (original, changed) in CONTROLS.items():
        if rtl.count(original) != 1:
            raise ValueError(f"control {name} requires a unique source anchor")
        cases[name] = rtl.replace(original, changed)
    return cases


def load_cohort(corpus_path):
    if corpus_path is None:
        contract_path = EXAMPLE / "contract.json"
        cases = cohort((EXAMPLE / "fifo.sv").read_bytes().decode())
        expected = {name: name == "reference" for name in cases}
        return (load_json(contract_path), cases, expected, "synthetic-fifo-depth3-v1",
                sha256(contract_path.read_bytes()))

    definition = load_json(corpus_path)
    cases, expected = {}, {}
    for variant in definition["variants"]:
        name = variant["name"]
        if name in cases or not re.fullmatch(r"[a-z][a-z0-9_]*", name):
            raise ValueError(f"invalid or duplicate case name: {name}")
        rtl = definition["controlled_rtl"]
        if "replace" in variant:
            original, changed = variant["replace"]
            if rtl.count(original) != 1:
                raise ValueError(f"control {name} requires a unique source anchor")
            rtl = rtl.replace(original, changed, 1)
        if sha256(rtl.encode()) != variant["rtl_sha256"] or variant["expected"] not in ("PASS", "FAIL"):
            raise ValueError(f"invalid case hash or expected verdict: {name}")
        cases[name] = rtl
        expected[name] = variant["expected"] == "PASS"
    if set(expected.values()) != {True, False}:
        raise ValueError("cohort requires passing and failing controls")
    return (definition["contract"], cases, expected, definition["cohort"],
            sha256(corpus_path.read_bytes()))


def study(root, tool, *, corpus_path=None):
    root.mkdir()
    contract, cases, expected, cohort_name, input_digest = load_cohort(corpus_path)
    results = {}
    for arm in ("isolated", "compact"):
        for name, rtl in cases.items():
            start = time.monotonic()
            case_dir = root / f"{arm}-{name}"
            report = check_candidate(contract, rtl, case_dir, tool=tool, strategy=arm)
            coverage = report["coverage"]
            simulation = report["simulation"]
            results.setdefault(arm, {})[name] = {
                "rtl_sha256": report["rtl_sha256"], "plan_sha256": report.get("plan_sha256"),
                "passed": report["passed"], "expected_pass": expected[name],
                "caught": (report["compile"]["status"] == "passed"
                           and simulation.get("execution_status") == "passed"
                           and simulation["status"] == "failed"
                           and any("signal" in row for row in simulation.get("failures", []))),
                "obligations": sorted(coverage.get("covered", []) + coverage.get("missing", [])),
                "input_tokens": 0, "output_tokens": 0, "model_calls": 0,
                "compiler_launches": int(report["compile"].get("launched", False)),
                "simulator_launches": int(simulation.get("launched", False)),
                "cycles": simulation.get("cycles", 0),
                "wall_seconds": round(time.monotonic() - start, 6),
                "compile_seconds": report["compile"].get("wall_seconds"),
                "simulation_seconds": simulation.get("wall_seconds"),
                "compile_peak_rss_kib": report["compile"].get("peak_rss_kib"),
                "simulation_peak_rss_kib": simulation.get("peak_rss_kib"),
                "output_bytes": sum(path.stat().st_size for path in case_dir.rglob("*") if path.is_file()),
            }
    isolated, compact = results["isolated"], results["compact"]
    comparable = all(
        isolated[name]["rtl_sha256"] == compact[name]["rtl_sha256"]
        and isolated[name]["obligations"]
        and isolated[name]["obligations"] == compact[name]["obligations"]
        and (isolated[name]["passed"] and compact[name]["passed"] if expected[name]
             else isolated[name]["caught"] and compact[name]["caught"])
        for name in cases
    )
    metrics = ("input_tokens", "output_tokens", "model_calls", "compiler_launches",
               "simulator_launches", "cycles")
    report = {
        "cohort": cohort_name, "tool": tool, "comparable": comparable, "arms": results,
        "corpus_sha256" if corpus_path else "contract_file_sha256": input_digest,
        "totals": {arm: {key: sum(case[key] for case in data.values()) for key in metrics}
                   for arm, data in results.items()},
    }
    write_json(root / "study.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tool", choices=("iverilog", "vcs"), default="iverilog")
    parser.add_argument("--corpus", type=Path, help="frozen development corpus")
    args = parser.parse_args(argv)
    try:
        report = study(args.output, args.tool, corpus_path=args.corpus)
    except (OSError, ValueError) as error:
        parser.exit(2, f"fifo_cost: {error}\n")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["comparable"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
