"""Run a matched Ibex feedback round and the structured dual-model arm."""

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl
from runtime.hardware.signal_dependency import build
from runtime.model_adapter import discover_codex
from runtime.waveform.clock_mapper import ClockMapper
from runtime.waveform.vcd_reader import read_vcd
from tools.ibex_prefetch_experiment import BENCH, FILES, HEADER, apply_edits, public_probe, select_arm
from tools.v23_baseline import CASE, LIMIT, agent_arm


TOP = "ibex_prefetch_buffer"
OBSERVED = ("valid", "addr", "instr_req", "instr_addr")
REGISTERS = ("valid_req_q", "rdata_outstanding_q", "fetch_addr_q", "fifo_ready")


def feedback_packet(mode, sources, initial, receipt, work):
    packet = {"status": receipt["status"]}
    if initial is not None:
        packet["initial_candidate_edits"] = initial
    if mode == "F0":
        return packet
    line, = receipt["measurements"]
    match = re.fullmatch(r"AICFLOW_PROBE valid=(\w+) head=(\w+) instr_req=(\w+) next=(\w+)", line)
    if not match:
        raise ValueError("unexpected first public observation")
    if mode == "F2" or mode == "D":
        names = ["tb.clk"] + ["tb." + n for n in OBSERVED] + ["tb.dut." + n for n in REGISTERS]
    else:
        names = ["tb.clk"]
    wave = read_vcd(work / "failure.vcd", signals=names)
    clocks = ClockMapper(wave, {"clk": {"signal": "tb.clk"}})
    packet.update({
        "first_mismatch_cycle": clocks.cycle("clk", wave.end_fs),
        "cycle_basis": "confirmed rising edges through the failed public check",
        "expected": dict(zip(OBSERVED, ("1", "0x00000100", "1", "0x00000108"))),
        "actual": dict(zip(OBSERVED, match.groups())),
        "transaction": "Two buffered words at 0x100 and 0x104. Request the word at 0x108 with decode stalled.",
        "assertion": "request_observation == 3'b111",
    })
    if mode == "F1":
        return packet
    manifest = CompileManifest.from_vcs(sources, ["+define+SYNTHESIS", "+incdir+.", *FILES],
                                        TOP, rtl_files=FILES)
    driver, compilation, result = compile_rtl(sources, manifest)
    if result["errors"]:
        raise ValueError("public source did not elaborate")
    graph = build(compilation, driver.sourceManager, sources)
    edges = graph.ancestors(TOP + ".instr_req_o", max_depth=4)
    ids = list(dict.fromkeys(e["assignment"] for e in edges if "assignment" in e))[:18]
    assignments = []
    for identifier in ids:
        row = graph.constructs[identifier]
        span = row["source"]
        if span:
            code = (sources / span["path"]).read_text().splitlines()
            assignments.append({"location": span, "reads": row["reads"], "targets": row["targets"],
                                "guards": row["guards"],
                                "rtl": "\n".join(code[span["start_line"] - 1:span["end_line"]])})
    packet.update({
        "dependency_slice": edges[:32],
        "related_assignments": assignments,
        "waveform_window": [{"time_fs": time, "values": {name: wave.value(name, time) for name in names[1:]}}
                            for time in [*clocks.edges["clk"][-3:], wave.end_fs]],
        "public_invariants": ["An issued instruction request holds its address until grant.",
                              "A branch invalidates previously fetched instructions.",
                              "Do not exceed the request and response storage capacity."],
    })
    return packet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("A", "B", "D", "F0", "F1", "F2"), required=True)
    parser.add_argument("--profile", choices=("registered", "compact-v1"), default="registered")
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--seed-receipt", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.profile == "compact-v1" and args.mode.startswith("F"):
        parser.error("compact-v1 compares the A, B and D model arms")
    if args.mode.startswith("F") and args.seed_receipt is None:
        parser.error("--seed-receipt is required for feedback ablation")
    out = args.out.resolve()
    out.mkdir()
    public = args.baseline.resolve() / "public"
    src = {name: (public / name).read_text() for name in FILES}
    case = next(row for line in args.dataset.read_text().splitlines()
                if (row := json.loads(line))["number"] == 907 and row["repo"] == "ibex")
    seed = None
    if args.mode.startswith("F"):
        frozen = json.loads(args.seed_receipt.read_text())
        if frozen["case"] != CASE or frozen["source_sha256"] != hashlib.sha256(src[FILES[0]].encode()).hexdigest():
            raise ValueError("feedback seed receipt does not match this case")
        seed = [{"file": FILES[0], **edit} for candidate in frozen["candidates"] if candidate["selected"]
                for edit in candidate["edits"]]
    failing = apply_edits(src, seed) if seed else src
    bench = out / "trace.sv"
    bench.write_text(BENCH.read_text().replace("module tb;", 'module tb;\n    initial begin $dumpfile("failure.vcd"); $dumpvars(0, tb); end', 1))
    probe = public_probe(public, failing, out / "initial", bench=bench)
    if probe["status"] != "FAIL":
        raise ValueError("expected failing initial public probe")
    if args.mode in {"D", "F2"}:
        # Use the same elaborated version as the observed failure.
        (out / "initial" / HEADER).write_bytes((public / HEADER).read_bytes())
    feedback = (feedback_packet(args.mode, out / "initial", seed, probe, out / "initial")
                if args.mode not in {"A", "B"} else None)
    proposals, session = agent_arm(args.mode, discover_codex(), public, src, out / "session",
                                   case["problem_statement"], feedback=feedback, retry=args.mode == "A",
                                   compact_planner=args.profile == "compact-v1")
    start = time.monotonic()
    arm = select_arm(public, src, out / "selection", [
        ("llm", item.get("edits") if isinstance(item, dict) else None) for item in proposals
    ], probe_budget=LIMIT.simulations - session.get("public_tool_simulations", 0))
    selection_seconds = time.monotonic() - start
    selection_status = session["status"]
    if selection_seconds + session.get("wall_seconds", 0) > LIMIT.wall_seconds:
        selection_status = "OVER_BUDGET"
        arm["selected"] = None
        (out / "selection/patches.jsonl").unlink(missing_ok=True)
    simulations = session.get("public_tool_simulations", 0) + sum(
        "probe" in attempt for attempt in arm["attempts"])
    (out / "result.json").write_text(json.dumps({
        "case": CASE, "arm": args.mode, "profile": args.profile, "budget": vars(LIMIT),
        "max_model_stages": 1 if args.mode.startswith("F") else 2,
        "inputs": {"rtl_sha256": {name: hashlib.sha256(text.encode()).hexdigest()
                                  for name, text in src.items()},
                   "public_bench_sha256": hashlib.sha256(BENCH.read_bytes()).hexdigest(),
                   "issue_sha256": hashlib.sha256(case["problem_statement"].encode()).hexdigest()},
        "initial_candidate": seed, "initial_simulations": 1, "feedback": feedback, "session": session,
        "public_simulations": simulations, "selection": arm, "selection_status": selection_status,
        "selection_wall_seconds": round(selection_seconds, 6),
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
