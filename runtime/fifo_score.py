"""Separate caller entrypoint for evaluating an already frozen FIFO."""

import argparse
import json
from pathlib import Path

from runtime.disk_guard import DiskGuardError
from runtime.fifo_freeze import verify_frozen
from runtime.fifo_plan import load_json, sha256
from runtime.fifo_sim import check_disk, run_bench, write_json


def score(frozen, bench, root, *, tool="iverilog"):
    """Run a caller-owned self-checking bench and keep its evidence here."""
    verify_frozen(frozen)
    root = Path(root).resolve()
    root.mkdir()
    check_disk(root)
    (root / "dut.sv").write_bytes(frozen["rtl"].encode())
    (root / "tb.sv").write_bytes(bench)
    compile_result, simulation = run_bench(root, tool, top="aic_fifo_eval_tb")
    passed = False
    if simulation is not None and simulation["status"] == "passed":
        lines = (root / simulation["log"]).read_bytes().splitlines()
        passed = lines.count(b"AIC_FIFO_EVAL_PASS") == 1
    report = {
        "freeze_sha256": frozen["freeze_sha256"], "evaluator_bench_sha256": sha256(bench),
        "tool": tool, "compile": compile_result, "simulation": simulation, "passed": passed,
    }
    write_json(root / "evaluation.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", type=Path, required=True)
    parser.add_argument("--bench", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="new evaluator-owned directory")
    parser.add_argument("--tool", choices=("iverilog", "vcs"), default="iverilog")
    args = parser.parse_args(argv)
    try:
        report = score(load_json(args.frozen), args.bench.read_bytes(), args.output, tool=args.tool)
    except (OSError, ValueError, DiskGuardError) as error:
        parser.exit(2, f"fifo_score: {error}\n")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
