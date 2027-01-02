"""V2.5 public FIFO checks and V2.6 bounded public-only repair."""

import argparse
import json
import subprocess
from pathlib import Path

from runtime.disk_guard import DiskGuardError
from runtime.fifo_freeze import freeze
from runtime.fifo_plan import MAX_RTL_BYTES, build_plan, json_bytes, load_json, validate_contract
from runtime.fifo_sim import check_candidate, check_disk, write_json
from runtime.model_adapter import discover_codex
from runtime.orchestration import EXECUTOR, public_stage

MAX_MODEL_CALLS = 3
MAX_TOKENS = 24_000
MAX_PROMPT_BYTES = 65_536
MODEL_TIMEOUT_SECONDS = 180


def propose(prompt):
    return public_stage(discover_codex(), EXECUTOR, prompt, timeout=MODEL_TIMEOUT_SECONDS)


def _public_observation(report):
    elaboration = report["elaboration"]
    compile_result = report["compile"]
    simulation = report["simulation"]
    coverage = report["coverage"]
    return {
        "contract_sha256": report["contract_sha256"], "rtl_sha256": report["rtl_sha256"],
        "plan_sha256": report.get("plan_sha256"),
        "elaboration": {key: elaboration[key] for key in ("status", "reason", "diagnostics", "bindings")
                        if key in elaboration},
        "compile": {key: compile_result[key] for key in ("status", "returncode", "reason")
                    if key in compile_result},
        "simulation": {key: simulation[key] for key in ("status", "execution_status", "returncode",
                                                       "reason", "cycles", "failures", "findings")
                       if key in simulation},
        "coverage": coverage,
    }


def _retryable(report):
    return "error" not in report and all(
        report[phase]["status"] not in ("unavailable", "tool_error")
        and report[phase].get("reason") not in ("tool timeout", "tool output limit")
        for phase in ("elaboration", "compile", "simulation")
    )


def repair(spec, rtl, root, *, model=propose, tool="iverilog",
           max_model_calls=2, token_budget=MAX_TOKENS, cache=None):
    """Public gate followed by zero or more public-only model proposals."""
    validate_contract(spec)
    if type(max_model_calls) is not int or not 0 <= max_model_calls <= MAX_MODEL_CALLS:
        raise ValueError("invalid model call limit")
    if type(token_budget) is not int or not 1 <= token_budget <= MAX_TOKENS:
        raise ValueError("invalid token budget")
    if not isinstance(rtl, str) or not 0 < len(rtl.encode()) <= MAX_RTL_BYTES:
        raise ValueError("invalid initial RTL size")
    root = Path(root).resolve()
    root.mkdir()
    result = {
        "version": 1, "attempts": [], "model_usage": [], "model_calls": 0,
        "input_tokens": 0, "output_tokens": 0, "freeze_sha256": None,
        "limits": {"model_calls": max_model_calls, "reported_total_tokens": token_budget,
                   "model_timeout_seconds": MODEL_TIMEOUT_SECONDS, "prompt_bytes": MAX_PROMPT_BYTES,
                   "candidate_bytes": MAX_RTL_BYTES},
    }

    seen = {}
    for attempt in range(max_model_calls + 1):
        report = public_check(spec, rtl, root / f"attempt-{attempt}", tool=tool, cache=cache)
        source_hash = report["rtl_sha256"]
        if source_hash in seen:
            report["duplicate_of_attempt"] = seen[source_hash]
        seen.setdefault(source_hash, attempt)
        result["attempts"].append(report)
        if report["passed"]:
            frozen = freeze(spec, rtl, report)
            write_json(root / "frozen.json", frozen)
            result.update(status="frozen", freeze_sha256=frozen["freeze_sha256"])
            break
        if not _retryable(report):
            result["status"] = "tool_blocked"
            break
        if attempt == max_model_calls:
            result["status"] = "attempt_budget_exhausted"
            break
        remaining = token_budget - result["input_tokens"] - result["output_tokens"]
        if remaining <= 0:
            result["status"] = "token_budget_exhausted"
            break
        prompt = json_bytes({
            "task": "Return only corrected raw SystemVerilog for this public FIFO. "
                    "Keep the declared bindings and obey the contract.",
            "contract": spec, "rtl": rtl, "observation": _public_observation(report),
            "remaining_reported_token_budget": remaining,
        })
        if len(prompt) > MAX_PROMPT_BYTES:
            result["status"] = "prompt_budget_exhausted"
            break
        try:
            check_disk(root)
            result["model_calls"] += 1
            candidate, metadata = model(prompt.decode())
            check_disk(root)
            usage = {field: metadata["usage"][field] for field in ("input_tokens", "output_tokens")}
            if any(type(count) is not int or count < 0 for count in usage.values()):
                raise ValueError("invalid reported token usage")
        except (OSError, DiskGuardError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
            result.update(status="model_failed", reason=type(error).__name__)
            break
        result["model_usage"].append(usage)
        for field, count in usage.items():
            result[field] += count
        if sum(usage.values()) > remaining:
            result["status"] = "token_budget_exhausted"
            break
        try:
            candidate_size = len(candidate.encode()) if isinstance(candidate, str) else 0
        except UnicodeEncodeError:
            result["status"] = "candidate_encoding_rejected"
            break
        if not 0 < candidate_size <= MAX_RTL_BYTES:
            result["status"] = "candidate_size_rejected"
            break
        rtl = candidate

    write_json(root / "repair.json", result)
    return result


def public_check(spec, rtl, output, *, tool, strategy="compact", cache=None):
    if cache is None:
        return check_candidate(spec, rtl, output, tool=tool, strategy=strategy)
    from runtime.fifo_cache import cached_check

    return cached_check(spec, rtl, output, cache, tool=tool, strategy=strategy)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("plan", "check", "repair"):
        sub = commands.add_parser(command)
        sub.add_argument("--contract", type=Path, required=True)
        if command != "plan":
            sub.add_argument("--rtl", type=Path, required=True)
            sub.add_argument("--output", type=Path, required=True, help="new evidence directory")
            sub.add_argument("--tool", choices=("iverilog", "vcs"), default="iverilog")
            sub.add_argument("--cache", type=Path, help="public-only Icarus trace cache directory")
        if command != "repair":
            sub.add_argument("--strategy", choices=("isolated", "compact"), default="compact")
        if command == "repair":
            sub.add_argument("--model-calls", type=int, default=2)
            sub.add_argument("--token-budget", type=int, default=MAX_TOKENS)
    args = parser.parse_args(argv)
    try:
        spec = load_json(args.contract)
        if args.command == "plan":
            print(json.dumps(build_plan(spec, args.strategy), sort_keys=True))
            return 0
        rtl = args.rtl.read_bytes().decode()
        if args.command == "check":
            report = public_check(spec, rtl, args.output, tool=args.tool, strategy=args.strategy, cache=args.cache)
            print(json.dumps(report, sort_keys=True))
            return 0 if report["passed"] else 1
        report = repair(spec, rtl, args.output, tool=args.tool, max_model_calls=args.model_calls,
                        token_budget=args.token_budget, cache=args.cache)
        print(json.dumps(report, sort_keys=True))
        return 0 if report["status"] == "frozen" else 1
    except (OSError, ValueError, DiskGuardError) as error:
        parser.exit(2, f"fifo_public: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
