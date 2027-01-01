"""Check frozen Ibex and WB2AXIP candidates against public RTL contracts."""

import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import time
from dataclasses import replace
from pathlib import Path

from runtime.hardware_checkers import Finding, Status, admission
from runtime.hardware_checkers.sampled import from_wave, ready_valid, reset
from runtime.hardware_checkers.static import optional_inspect, parameter_sweep, snapshot_findings
from runtime.waveform.vcd_reader import read_vcd
from tools.axis_repair_pilot import apply_candidate
from tools.ibex_prefetch_experiment import FILES, HEADER, apply_edits, select_arm
from tools.wb2axip_replay import BUGGY, RTL, TOP

IBEX_TOP = "ibex_prefetch_buffer"
IBEX_CONTRACT = Path(__file__).with_name("v24_ibex_contract.sv").resolve()


def simulate(work, rtl, bench, top, simulator):
    if simulator == "vcs":
        build = ["vcs", "-full64", "-sverilog", "-timescale=1ns/1ps",
                 "+define+SYNTHESIS", "+define+AICFLOW_VCS_ASSERTIONS", "+incdir+.", "-top", top,
                 "-o", "simv", *rtl, str(bench)]
        command = ["./simv"]
    else:
        build = ["iverilog", "-g2012", "-DSYNTHESIS", "-I.", "-s", top, "-o", "simv", *rtl, str(bench)]
        command = ["vvp", "./simv"]
    for step, argv, timeout, failure in (
        ("compile", build, 60, "COMPILE_FAIL"), ("simulation", command, 20, "INFRA_ERROR"),
    ):
        try:
            result = subprocess.run(argv, cwd=work, capture_output=True, text=True, timeout=timeout)
        except FileNotFoundError:
            return "TOOL_UNAVAILABLE", 0
        except subprocess.TimeoutExpired:
            return "TIMEOUT", int(step == "simulation")
        (work / f"{step}.log").write_text(result.stdout + result.stderr)
        if result.returncode:
            if simulator == "vcs" and any(marker in result.stdout + result.stderr
                                          for marker in ("Unable to checkout", "License checkout", "Error-[ITSFM]")):
                return "INFRA_ERROR", int(step == "simulation")
            return failure, int(step == "simulation")
    if "AICFLOW_CONTRACT_COMPLETE" not in result.stdout.splitlines():
        return "INFRA_ERROR", 1
    return "PASS", 1


def trace_checks(work, root, mappings, checks, location):
    signals = {key: f"{root}.{name}" for key, name in mappings.items()}
    try:
        capture = read_vcd(work / "contract.vcd", signals=[f"{root}.clk", *signals.values()])
        rows = from_wave(capture, f"{root}.clk", signals)
    except ModuleNotFoundError as error:
        return [Finding("TRACE", Status.TOOL_UNAVAILABLE, "info", location,
                        {"module": error.name}, "The VCD reader dependency is unavailable.")]
    except (OSError, KeyError, ValueError) as error:
        return [Finding("TRACE", Status.INCONCLUSIVE, "info", location,
                        {"reason": str(error)}, "The declared trace could not be evaluated.")]
    return [replace(finding, location=location,
                    evidence={**finding.evidence, "waveform_sha256": capture.sha256})
            for finding in checks(rows)]


def ibex_inspect(root):
    return optional_inspect(root, IBEX_TOP, FILES, defines=["SYNTHESIS"], include_dirs=["."])


def ibex_checks(work, public, variant, simulator, before):
    work.mkdir()
    for name, text in variant.items():
        (work / name).write_text(text)
    shutil.copyfile(public / HEADER, work / HEADER)
    location = {"path": FILES[0]}
    start = time.monotonic()
    findings = snapshot_findings(before, ibex_inspect(work), location)
    status, simulations = simulate(work, FILES, IBEX_CONTRACT, "v24_ibex_contract", simulator)
    if status == "PASS":
        def checks(rows):
            return [ready_valid(rows, payload=["address"]),
                    reset(rows, cleared={"outstanding": 0})]

        findings.extend(trace_checks(work, "v24_ibex_contract", {
            "reset": "reset_active", "valid": "instr_req", "ready": "grant",
            "address": "instr_addr", "outstanding": "outstanding",
        }, checks, location))
    decision = "REJECT" if status == "COMPILE_FAIL" else admission(findings)
    return {"decision": decision, "status": status, "simulations": simulations,
            "wall_seconds": round(time.monotonic() - start, 6), "findings": [f.to_dict() for f in findings]}


def wb2axip_checks(root, out, simulator):
    """Observe a separate parameterized stall stimulus on public development RTL."""
    out.mkdir()
    bench = out / "bench.sv"
    bench.write_text("""`timescale 1ns/1ps
module wb24;
    localparam WIDTH = 24;
    reg clk = 0, rst_n = 0, ready = 1;
    wire valid, last;
    wire [WIDTH-1:0] data;
    wire [WIDTH/8-1:0] strb;
    wire reset_active = !rst_n;
    always #5 clk = ~clk;
    xlnxstream_2018_3 #(.C_M_START_COUNT(5), .C_M_AXIS_TDATA_WIDTH(WIDTH)) dut (
        .M_AXIS_ACLK(clk), .M_AXIS_ARESETN(rst_n), .M_AXIS_TREADY(ready),
        .M_AXIS_TVALID(valid), .M_AXIS_TDATA(data), .M_AXIS_TSTRB(strb), .M_AXIS_TLAST(last)
    );
    `ifdef AICFLOW_VCS_ASSERTIONS
    assert property (@(posedge clk) disable iff (reset_active)
                     (valid && !ready) |=> (valid && $stable({data,strb,last})))
        else $display("AICFLOW_SVA_STABILITY_VIOLATION");
    `endif
    initial begin
        $dumpfile("contract.vcd");
        $dumpvars(1, wb24);
        repeat (3) @(negedge clk);
        rst_n = 1;
        repeat (80) begin
            @(negedge clk);
            if (valid && data == 7) begin
                ready = 0;
                repeat (3) @(negedge clk);
                ready = 1;
                repeat (3) @(negedge clk);
                $display("AICFLOW_CONTRACT_COMPLETE");
                $finish(0);
            end
        end
        $fatal(1, "fixture never reached data 7");
    end
endmodule
""")
    before = optional_inspect(root, TOP, [BUGGY])
    comparison = json.loads((root.parent / "comparison.json").read_text())["arms"]["B"]
    result = {}
    for label, source in (("buggy", root / BUGGY), ("reference", root / RTL),
                          ("candidate", root.parent / "B" / f"frozen_{RTL}")):
        work = out / label
        work.mkdir()
        if label == "candidate":
            selection = comparison["selected"]
            if not selection:
                result[label] = {"status": "NOT_RUN"}
                continue
            if source.exists():
                content = source.read_bytes()
            else:
                attempt = next(row for row in comparison["attempts"] if row.get("sha256") == selection["sha256"])
                content = apply_candidate((root / BUGGY).read_text(), attempt["edits"]).encode()
            if hashlib.sha256(content).hexdigest() != selection["sha256"]:
                raise ValueError("WB2AXIP sealed candidate digest mismatch")
            (work / RTL).write_bytes(content)
        else:
            shutil.copyfile(source, work / RTL)
        start = time.monotonic()
        location = {"path": RTL}
        status, simulations = simulate(work, [RTL], bench, "wb24", simulator)
        static = optional_inspect(work, TOP, [RTL])
        findings = snapshot_findings(before, static, location)
        if static is not None:
            findings += parameter_sweep(lambda profile: optional_inspect(work, TOP, [RTL], parameters=profile),
                                        [{"C_M_AXIS_TDATA_WIDTH": str(width), "C_M_START_COUNT": str(delay)}
                                         for width, delay in ((8, 1), (24, 5), (32, 19))], location)
        if status == "PASS":
            findings.extend(trace_checks(work, "wb24", {
                "reset": "reset_active", "valid": "valid", "ready": "ready",
                "data": "data", "strb": "strb", "last": "last",
            }, lambda rows: [ready_valid(rows, payload=["data", "strb", "last"])], location))
        sva_count = ((work / "simulation.log").read_text().count("AICFLOW_SVA_STABILITY_VIOLATION")
                     if status == "PASS" and simulator == "vcs" else None)
        wave_violation = any(f.status == Status.SIMULATION_VIOLATION for f in findings)
        result[label] = {"status": status, "simulations": simulations,
                         "wall_seconds": round(time.monotonic() - start, 6),
                         "rtl_sha256": hashlib.sha256((work / RTL).read_bytes()).hexdigest(),
                         "decision": "REJECT" if status == "COMPILE_FAIL" else admission(findings),
                         "sva_stability_violations": sva_count,
                         "sva_agrees_with_waveform": bool(sva_count) == wave_violation if sva_count is not None else None,
                         "findings": [f.to_dict() for f in findings]}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--simulator", choices=("vcs", "iverilog"), required=True)
    parser.add_argument("--proposals", type=Path, required=True)
    parser.add_argument("--include-v19", action="store_true")
    args = parser.parse_args()
    out, run = args.out.resolve(), args.run.resolve()
    out.mkdir()
    public = run / "baseline/public"
    sources = {name: (public / name).read_text() for name in FILES}
    before = ibex_inspect(public)
    history = json.loads(args.proposals.read_text())
    proposal_pairs = [(attempt["origin"], attempt["edits"]) for attempt in history["attempts"]]
    if args.include_v19:
        from tools.axis_repair_arms import mix
        from tools.ibex_prefetch_experiment import rule_proposals

        rules = json.loads((run / "baseline/rule-source.json").read_text())["rule_candidates"]
        proposal_pairs = list(mix(list(rule_proposals(rules)), proposal_pairs))
    cached = {}

    def checker(rtl, directory, digest):
        if digest not in cached:
            cached[digest] = ibex_checks(directory, public, rtl, args.simulator, before)
        return cached[digest]

    start = time.monotonic()
    base = select_arm(public, sources, out / "without", proposal_pairs)
    base_seconds = time.monotonic() - start
    start = time.monotonic()
    enabled = select_arm(public, sources, out / "with", proposal_pairs, checker=checker)
    enabled_seconds = time.monotonic() - start
    result = {
        "mode": "offline_paired_candidate_replay", "simulator": args.simulator,
        "source_receipt": args.proposals.name, "v19_enabled": args.include_v19,
        "ibex": {"without": base, "with": enabled, "without_seconds": round(base_seconds, 6),
                 "with_seconds": round(enabled_seconds, 6),
                 "checker_simulations": sum(row["simulations"] for row in cached.values())},
        "wb2axip": wb2axip_checks(run / f"wb2axip-{args.simulator}" / "public-case",
                                 out / "wb2axip", args.simulator),
        "standalone_controls": {
            "ibex_buggy": ibex_checks(out / "ibex-buggy", public, sources, args.simulator, before),
            "ibex_reference": ibex_checks(out / "ibex-reference", public, {
                name: (run / "baseline/private/reference/rtl" / name).read_text() for name in FILES
            }, args.simulator, before),
        },
    }
    (out / "replay.json").write_text(json.dumps(result, indent=2) + "\n")
    with (out / "replay.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["case", "variant", "decision", "simulation_status", "rule_id", "rule_status"])
        for case, rows in (("WB2AXIP", result["wb2axip"]), ("Ibex #907", result["standalone_controls"]),
                           ("Ibex #907 candidate", cached)):
            for variant, row in rows.items():
                for finding in row.get("findings", []):
                    writer.writerow([case, variant, row["decision"], row["status"],
                                     finding["rule_id"], finding["status"]])


if __name__ == "__main__":
    main()
