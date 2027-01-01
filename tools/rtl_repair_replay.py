"""Qualify the pinned ASPLOS RTL-Repair AXI Stream adapter case."""

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path


CASE_PATH = Path("benchmarks/fpga-debugging/axis-adapter-s3")
ARTIFACT_REVISION = "71e1afc0b9a2327d008b46acd415cf3f0343a938"
INPUTS = {
    "axis_adapter.v": "db84e94006678799c0cc4a7e8b51fe57e2ff94351fa3243e021efb8457c523dc",
    "axis_adapter_bug_s3.v": "8651350d4db3ec2c29589d0ba6a1b2ef1cab1034efbdc6a5ea4f3ca867dff775",
    "tb.v": "29736d2a017a0fe181274747379e993246aab12e9347e33dd89cdecd9aa87d75",
    "tb.csv": "dfa54134e3c784597e6aa3160fe6034e67020e7050050b1f5b8df91f8d74c270",
}
FIFO_CASE_PATH = CASE_PATH.parent / "axis-frame-fifo-d11"
FIFO_INPUTS = {
    "axis_frame_fifo.v": "67ebe2c0a7aca0ceacd79c82f0c57806055218e8fdaaa71dff63b07d867dd312",
    "axis_frame_fifo_bug_d11.v": "984d5d1a52912f7a3d18759d19bdfcb2a593584976076d1f005f8f9e7582d304",
    "tb.v": "7439ea758e4e1d1e7a5fd0038636aef056f32b4bbaf0c3b6a84b33106cfbd9a2",
    "tb.csv": "6bfae0272bef07ce2ef10c91a54f888c5b5ac5acb491c53703e6eb5d325b791a",
}
BENCHMARKS = {
    CASE_PATH.name: (CASE_PATH, INPUTS, "axis_adapter.v", "axis_adapter_bug_s3.v"),
    FIFO_CASE_PATH.name: (FIFO_CASE_PATH, FIFO_INPUTS,
                        "axis_frame_fifo.v", "axis_frame_fifo_bug_d11.v"),
}


def run_logged(command, workspace, name, timeout):
    with (workspace / name).open("w") as log:
        subprocess.run(command, cwd=workspace, stdout=log, stderr=subprocess.STDOUT,
                       timeout=timeout, check=True)


def compare_trace(oracle, trace):
    with oracle.open(newline="") as expected_file, trace.open(newline="") as actual_file:
        expected_rows = csv.reader(expected_file, skipinitialspace=True)
        actual_rows = csv.reader(actual_file, skipinitialspace=True)
        header = next(expected_rows)
        if next(actual_rows, None) != header:
            raise ValueError("trace header differs from the upstream oracle")
        for row, expected in enumerate(expected_rows):
            actual = next(actual_rows, [])
            if len(expected) != len(header) or len(actual) != len(header):
                raise ValueError(f"missing or malformed trace row {row}")
            for signal, left, right in zip(header, expected, actual):
                if left.strip().lower() not in ("x", right.strip().lower()):
                    return {"oracle_pass": False, "first_mismatch_row": row, "signal": signal}
        return {"oracle_pass": True, "first_mismatch_row": None}


def pinned_case(artifact, benchmark=CASE_PATH.name):
    path, inputs, _, _ = BENCHMARKS[benchmark]
    case = artifact / path
    for name, digest in inputs.items():
        if hashlib.sha256((case / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"upstream input digest mismatch: {name}")
    return case


def simulate(rtl, bench, workspace, simulator):
    sources = [str(rtl), str(bench)]
    if simulator == "vcs":
        compile_command = ["vcs", "-full64", "-sverilog", *sources]
        simulate_command = ["./simv"]
    else:
        compile_command = ["iverilog", "-g2012", "-o", "simv", *sources]
        simulate_command = ["vvp", "simv"]
    run_logged(compile_command, workspace, "compile.log", 60)
    run_logged(simulate_command, workspace, "simulation.log", 20)


def qualify(artifact, output, simulator, benchmark=CASE_PATH.name):
    case = pinned_case(artifact, benchmark)
    _, inputs, reference, buggy = BENCHMARKS[benchmark]
    output.mkdir()
    results = {}
    for version, rtl in (("reference", reference), ("buggy", buggy)):
        workspace = output / version
        workspace.mkdir()
        simulate(case / rtl, case / "tb.v", workspace, simulator)
        results[version] = compare_trace(case / "tb.csv", workspace / "output.txt")
    qualified = results["reference"]["oracle_pass"] and not results["buggy"]["oracle_pass"]
    receipt = {"case": benchmark, "artifact_revision": ARTIFACT_REVISION, "simulator": simulator,
               "qualified": qualified, "inputs": inputs, "results": results}
    (output / "qualification.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return 0 if qualified else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="New directory for logs and receipt")
    parser.add_argument("--simulator", choices=["vcs", "iverilog"], default="vcs")
    parser.add_argument("--case", choices=BENCHMARKS, default=CASE_PATH.name)
    args = parser.parse_args(argv)
    try:
        return qualify(args.artifact.resolve(), args.out.resolve(), args.simulator, args.case)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"RTL-Repair qualification blocked: {error}. Logs: {args.out}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
