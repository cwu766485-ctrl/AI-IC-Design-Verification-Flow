"""Validate a frozen AXI pilot candidate against an independent scoreboard."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from tools.rtl_repair_replay import pinned_case, simulate


BENCH = Path(__file__).with_name("axis_adapter_holdout.sv").resolve()
RELEASE_BENCH = Path(__file__).with_name("axis_adapter_release_holdout.sv").resolve()
PASS_MARKER = "AXIS_HOLDOUT_PASS"


def assess(rtl, workspace, simulator, bench=BENCH):
    workspace.mkdir()
    completed = True
    try:
        simulate(rtl, bench, workspace, simulator)
    except subprocess.CalledProcessError:
        completed = False
    log = workspace / "simulation.log"
    if not log.exists():
        return {"status": "BLOCKED"}
    # VCS can return zero after a testbench $fatal. The assertion is the oracle.
    return classify_log(log.read_text(), completed)


def classify_log(log, completed):
    lines = log.splitlines()
    for line in lines:
        for marker in ("byte mismatch:", "stall mismatch:"):
            if marker in line:
                return {"status": "FAIL", "detail": line.split(marker, 1)[1].strip()}
    if completed and PASS_MARKER in lines:
        return {"status": "PASS"}
    return {"status": "BLOCKED"}


def run(case, selection, output, simulator, bench=BENCH):
    receipt = json.loads((selection / "selection.json").read_text())
    candidate = selection / "frozen_axis_adapter.v"
    digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
    if digest != receipt["selected_sha256"]:
        raise ValueError("candidate digest differs from the frozen selection receipt")
    output.mkdir()
    cases = {"reference": case / "axis_adapter.v", "buggy": case / "axis_adapter_bug_s3.v",
             "candidate": candidate}
    results = {name: assess(rtl, output / name, simulator, bench) for name, rtl in cases.items()}
    expected = {"reference": "PASS", "buggy": "FAIL", "candidate": "PASS"}
    success = all(results[name]["status"] == status for name, status in expected.items())
    findings = {"case": "axis-adapter-s3", "simulator": simulator, "candidate_sha256": digest,
                "bench_sha256": hashlib.sha256(bench.read_bytes()).hexdigest(),
                "results": results, "verified": success}
    (output / "holdout.json").write_text(json.dumps(findings, indent=2) + "\n")
    return 0 if success else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--simulator", choices=["iverilog", "vcs"], required=True)
    parser.add_argument("--suite", choices=["short-frames", "multi-beat"], default="short-frames")
    args = parser.parse_args()
    try:
        return run(pinned_case(args.artifact.resolve()), args.selection.resolve(),
                   args.out.resolve(), args.simulator,
                   RELEASE_BENCH if args.suite == "multi-beat" else BENCH)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"AXI holdout blocked: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
