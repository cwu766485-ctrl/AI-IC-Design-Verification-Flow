"""Check frozen AXI adapter candidates on a bounded public AXI stream trace."""

import argparse
import csv
import hashlib
import json
import time
from pathlib import Path

from runtime.hardware_checkers import admission
from runtime.hardware_checkers.sampled import ordered_transfers, ready_valid
from runtime.hardware_checkers.static import optional_inspect, snapshot_findings
from tools.axis_repair_pilot import restore_candidate
from tools.rtl_repair_replay import BENCHMARKS, pinned_case
from tools.v24_checker_replay import simulate, trace_checks


BENCH = Path(__file__).with_name("v24_axis_contract.sv").resolve()
CASE = "axis-adapter-s3"


def check(rows):
    expected = []
    valid_frame = True
    for row in rows:
        if row["reset"] != 0 or (row["input_valid"], row["input_ready"]) != (1, 1):
            continue
        if row["input_data"] is None or row["input_keep"] not in {1, 3, 7, 15}:
            valid_frame = False
            break
        length = row["input_keep"].bit_count()
        for lane in range(length):
            expected.append(((row["input_data"] >> (8 * lane)) & 255, int(lane == length - 1), 1))
    findings = [ready_valid(rows, payload=["data", "last", "keep", "user"])]
    if valid_frame and expected:
        findings.append(ordered_transfers(rows, expected=expected, fields=("data", "last", "keep"), drained=True))
    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--simulator", choices=("vcs", "iverilog"), required=True)
    parser.add_argument("--selection", type=Path, nargs=2, required=True)
    args = parser.parse_args()
    case = pinned_case(args.artifact.resolve())
    _, _, reference, buggy = BENCHMARKS[CASE]
    out = args.out.resolve()
    out.mkdir()
    controls = {"buggy": (case / buggy).read_text(), "reference": (case / reference).read_text()}
    for name, receipt in zip(("v21", "v22"), args.selection):
        archived = json.loads(receipt.read_text())
        _, controls[name] = restore_candidate(controls["buggy"], archived)
    location = {"path": reference}
    parameters = {"INPUT_DATA_WIDTH": "32", "OUTPUT_DATA_WIDTH": "8"}
    before = optional_inspect(case, "axis_adapter", [buggy], parameters=parameters)
    result = {}
    for name, source in controls.items():
        work = out / name
        work.mkdir()
        (work / reference).write_text(source)
        start = time.monotonic()
        status, count = simulate(work, [reference], BENCH, "v24_axis_contract", args.simulator)
        static = optional_inspect(work, "axis_adapter", [reference], parameters=parameters)
        findings = snapshot_findings(before, static, location)
        if status == "PASS":
            findings.extend(trace_checks(work, "v24_axis_contract", {
                "reset": "reset_active", "valid": "valid", "ready": "ready", "data": "data",
                "keep": "keep", "last": "last", "user": "user_out",
                "input_valid": "input_valid", "input_ready": "input_ready",
                "input_data": "input_data", "input_keep": "input_keep",
            }, check, location))
        result[name] = {"candidate_sha256": hashlib.sha256(source.encode()).hexdigest(),
                        "status": status, "simulations": count,
                        "wall_seconds": round(time.monotonic() - start, 6),
                        "decision": "REJECT" if status == "COMPILE_FAIL" else admission(findings),
                        "findings": [f.to_dict() for f in findings]}
    (out / "axis-contract.json").write_text(json.dumps({
        "case": CASE, "simulator": args.simulator, "bench_sha256": hashlib.sha256(BENCH.read_bytes()).hexdigest(),
        "variants": result,
    }, indent=2) + "\n")
    with (out / "axis-contract.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["variant", "decision", "status", "simulations", "wall_seconds"])
        for name, row in result.items():
            writer.writerow([name, row["decision"], row["status"], row["simulations"], row["wall_seconds"]])


if __name__ == "__main__":
    main()
