"""Score a complete sealed FIFO pilot batch without invoking candidate generation."""

import argparse
import json
from pathlib import Path

from runtime.fifo_plan import sha256
from runtime.fifo_sim import run_bench, write_json


def score_batch(run, protocol, bench, out, tool="iverilog"):
    protocol_hash = sha256(protocol.read_bytes())
    sealed = json.loads(protocol.read_text())
    bench_bytes = bench.read_bytes()
    bench_hash = sha256(bench_bytes)
    if bench_hash != sealed["independent_bench_hash"]:
        raise ValueError("independent bench differs from preregistration")
    candidates = {}
    for arm in sealed["arms"]:
        folder = run / f"arm-{arm}"
        row = json.loads((folder / "result.json").read_text())
        if row["protocol_sha256"] != protocol_hash or row["arm"] != arm or row["case"] != sealed["case"]:
            raise ValueError("arm receipt does not match protocol")
        candidate = (folder / "frozen.sv").read_bytes() if row["selected_sha256"] else None
        if candidate is not None and sha256(candidate) != row["selected_sha256"]:
            raise ValueError("candidate digest mismatch")
        candidates[arm] = candidate
    out.mkdir(exist_ok=True)
    for arm, candidate in candidates.items():
        work = out / arm
        record = work / "evaluation.json"
        binding = {"protocol_sha256": protocol_hash, "bench_sha256": bench_hash,
                   "candidate_sha256": sha256(candidate) if candidate is not None else None, "tool": tool}
        if record.exists():
            saved = json.loads(record.read_text())
            if any(saved.get(key) != value for key, value in binding.items()):
                raise ValueError("existing score differs from requested evaluation")
            for name, expected in saved.get("log_hashes", {}).items():
                if name not in {"compile.log", "simulation.log"} or sha256((work / name).read_bytes()) != expected:
                    raise ValueError("existing score log failed integrity check")
            continue
        if work.exists():
            index = 1
            while (out / f".{arm}.interrupted-{index}").exists():
                index += 1
            work.rename(out / f".{arm}.interrupted-{index}")
        work.mkdir()
        received = {"case": sealed["case"], "arm": arm, "status": "NOT_RUN", **binding}
        if candidate is not None:
            (work / "dut.sv").write_bytes(candidate)
            (work / "tb.sv").write_bytes(bench_bytes)
            compile_result, sim = run_bench(work, tool, top="independent")
            received.update(compile=compile_result, simulation=sim, status="INFRA_ERROR")
            if compile_result.get("reason") == "tool timeout" or sim and sim.get("reason") == "tool timeout":
                received["status"] = "TIMEOUT"
            elif compile_result["status"] == "failed":
                received["status"] = "COMPILE_FAIL"
            elif sim and (work / "simulation.log").is_file():
                log = (work / "simulation.log").read_text()
                if "EVAL_MISMATCH " in log:
                    received["status"] = "FUNCTIONAL_FAIL"
                elif sim["status"] == "passed" and sum(line.startswith("EVAL_PASSED ") for line in log.splitlines()) == 1:
                    received["status"] = "PASS"
            received["log_hashes"] = {name: sha256((work / name).read_bytes())
                                      for name in ("compile.log", "simulation.log") if (work / name).is_file()}
        temporary = work / ".evaluation.pending"
        write_json(temporary, received)
        temporary.replace(record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "protocol", "bench", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--tool", choices=("iverilog", "vcs"), default="iverilog")
    args = parser.parse_args()
    score_batch(args.run, args.protocol, args.bench, args.out, args.tool)


if __name__ == "__main__":
    main()
