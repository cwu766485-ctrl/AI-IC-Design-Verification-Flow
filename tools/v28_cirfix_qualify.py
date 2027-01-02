"""Qualify functional RTL cases against the published CirFix original oracle."""

import argparse
import csv
import hashlib
import json
import subprocess
import tomllib
from pathlib import Path

from runtime.fifo_sim import check_disk

REVISION = "71e1afc0b9a2327d008b46acd415cf3f0343a938"
REGISTERED = {
    "decoder_3_to_8": ("kgoliya_buggy1", "wadden_buggy1"),
    "first_counter_overflow": ("wadden_buggy1", "buggy_counter", "buggy_overflow"),
    "flip_flop": ("wadden_buggy1", "wadden_buggy2"),
    "fsm_full": ("wadden_buggy1", "ssscrazy_buggy1", "buggy_num"),
    "lshift_reg": ("wadden_buggy1", "kgoliya_buggy1"),
    "mux_4_1": ("wadden_buggy1", "kgoliya_buggy1"),
    "sdram_controller": ("wadden_buggy1", "buggy_githubbug"),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare(oracle, observed):
    def rows(path):
        with path.open(newline="") as stream:
            return [[field.strip().lower() for field in row] for row in csv.reader(stream)]
    expected, actual = rows(oracle), rows(observed)
    if not expected or not actual or expected[0] != actual[0]:
        return {"status": "INFRA_ERROR", "reason": "missing or different trace header"}
    for index, (left, right) in enumerate(zip(expected[1:], actual[1:])):
        if len(left) != len(right):
            return {"status": "INFRA_ERROR", "reason": "malformed trace"}
        changed = [name for name, e, a in zip(expected[0], left, right) if e not in {"x", a}]
        if changed:
            return {"status": "FUNCTIONAL_FAIL", "first_mismatch_row": index, "signals": changed}
    if len(expected) != len(actual) or len(expected) < 2:
        return {"status": "INFRA_ERROR", "reason": "empty or different trace length"}
    return {"status": "PASS", "rows": len(expected) - 1}


def qualify_variant(source, bench, workspace):
    workspace.mkdir()
    check_disk(workspace)
    compile_command = ["iverilog", "-g2012", "-I", str(source.parent), "-o", "simv",
                       str(source), *(str(source.parent / name) for name in bench["sources"])]
    for phase, command in (("compile", compile_command), ("simulate", ["vvp", "simv"])):
        try:
            result = subprocess.run(command, cwd=workspace, capture_output=True, timeout=20)
        except subprocess.TimeoutExpired:
            return {"status": "TIMEOUT", "phase": phase}
        except OSError:
            return {"status": "INFRA_ERROR", "phase": phase}
        (workspace / (phase + ".log")).write_bytes(result.stdout + result.stderr)
        if result.returncode:
            return {"status": "COMPILE_FAIL" if phase == "compile" else "INFRA_ERROR", "phase": phase}
    trace = workspace / bench["output"]
    if not trace.is_file():
        return {"status": "INFRA_ERROR", "reason": "trace absent"}
    return compare(source.parent / bench["oracle"], trace)


def run(artifact, output):
    output.mkdir()
    rows = []
    for project, names in REGISTERED.items():
        root = artifact / "benchmarks/cirfix" / project
        info = tomllib.loads((root / "project.toml").read_text())
        bench = next(bench for bench in info["testbenches"] if bench["name"] == "oracle-full")
        variants = {item["name"]: item for item in info["bugs"]}
        reference = qualify_variant(root / variants[names[0]]["original"], bench, output / (project + "-control"))
        for name in names:
            bug = variants[name]
            result = qualify_variant(root / bug["buggy"], bench, output / f"{project}-{name}")
            rows.append({
                "case_id": f"cirfix/{project}/{name}", "repository": "ekiwi/rtl-repair",
                "lineage": "CirFix benchmark collection", "revision": REVISION,
                "module": info["project"]["toplevel"], "functional_requirement": "Published original I/O oracle",
                "bug_category": "benchmark-seeded RTL change", "public_testbench": None,
                "independent_evaluation": "CirFix oracle-full qualification", "data_split": "VALIDATION",
                "prior_exposure": "Public benchmark; V2.x provenance not established for blind enrollment",
                "source_hash": digest(root / bug["buggy"]),
                "evaluator_hashes": {filename: digest(root / filename) for filename in [*bench["sources"], bench["oracle"]]},
                "qualification_status": "PASS" if reference["status"] == "PASS"
                and result["status"] == "FUNCTIONAL_FAIL" else "INFRA_ERROR"
                if any(item["status"] in {"INFRA_ERROR", "TIMEOUT", "COMPILE_FAIL"} for item in (reference, result))
                else "NOT_REPRODUCED",
                "reference": reference, "buggy": result,
            })
    (output / "qualification.json").write_text(json.dumps(rows, indent=2) + "\n")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = run(args.artifact.resolve(), args.out.resolve())
    print(json.dumps({"attempted": len(rows), "qualified": sum(row["qualification_status"] == "PASS" for row in rows)}))


if __name__ == "__main__":
    main()
