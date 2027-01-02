"""Run one preregistered four-arm FIFO development comparison."""

import argparse
import json
import shutil
import time
from pathlib import Path

from runtime.fifo_plan import json_bytes, sha256, require_rtl
from runtime.fifo_sim import check_candidate, run_bench, write_json
from runtime.isolation import clean_environment, fresh_home, sandbox_probe
from runtime.model_adapter import discover_codex
from runtime.orchestration import PLANNER, EXECUTOR
from tools.axis_repair_pilot import apply_candidate, parse_candidates
from tools.fifo_cost import load_cohort, EXAMPLE
from tools.v23_baseline import LIMIT, PublicCalls, StageError, compact_plan_input, remaining_budget, stage

ARMS = "ABCD"
CASE = "fifo-development/replace_at_full"
FILE = "dut.sv"
REQUIREMENTS = (
    "Repair the depth-three single-clock show-ahead FIFO. During synchronous active-high "
    "reset clear pending data and pointers. Preserve ordering, flags and interface. "
    "When full, accept a simultaneous pop and push and keep occupancy full. At empty, "
    "a simultaneous push and pop bypasses input data. Each accepted operation advances "
    "the corresponding pointer modulo depth. A single request beyond capacity or empty is ignored."
)
GUIDANCE = (
    "Use only bundle/input. You may use the shell and run the same public simulation gateway "
    "with python3 probe.py output/edits.json. The probe file is a JSON list of edits. "
    "Each edit has line (one-based), old (trimmed exact existing line), new (replacement line). "
    "Return JSON {\"candidates\":[{\"edits\":[...]}]} with up to three candidates, at most four "
    "changed lines each. Source anchors always refer to original dut.sv. "
)
BENCH = EXAMPLE / "v28_base_bench.sv"


def probe(public, source, directory):
    require_rtl(source)
    directory.mkdir()
    (directory / FILE).write_text(source)
    shutil.copyfile(public, directory / "tb.sv")
    compile_report, simulation = run_bench(directory, "iverilog")
    report = {"status": "COMPILE_FAIL" if compile_report["status"] == "failed" else "INFRA_ERROR",
              "compile": compile_report, "simulation": simulation}
    if simulation is not None:
        log = (directory / "simulation.log").read_text()
        failure = next((line.split("PILOT_FAIL ", 1)[1] for line in log.splitlines() if "PILOT_FAIL " in line), None)
        if failure:
            report.update(status="FUNCTIONAL_FAIL", first_mismatch=failure)
        elif simulation["status"] == "passed" and "PILOT_PASS" in log.splitlines():
            report["status"] = "PASS"
    return report


def evidence(path, spec, observation):
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl
    from runtime.hardware.signal_dependency import build
    from runtime.waveform.vcd_reader import read_vcd
    from runtime.hardware_checkers.sampled import from_wave

    manifest = CompileManifest.from_vcs(path, [FILE], spec["top"], rtl_files=[FILE])
    driver, comp, summary = compile_rtl(path, manifest)
    if summary["errors"]:
        raise ValueError("seed does not elaborate")
    graph = build(comp, driver.sourceManager, path)
    target = spec["top"] + "." + spec["ports"]["data_out"]
    deps = graph.ancestors(target, max_depth=4)[:20]
    fields = {name: f"aic_fifo_tb.dut.{name}" for name in ("push", "pop", "full", "empty", "count", "rd_ptr", "wr_ptr")
              if name not in {"rd_ptr", "wr_ptr"}}
    wave = read_vcd(path / "public.vcd", signals=["aic_fifo_tb.clk", *fields.values()])
    return {"first_mismatch": observation["first_mismatch"], "dependency_slice": deps,
            "sampled_edges": from_wave(wave, "aic_fifo_tb.clk", fields)[-5:]}


def run_arm(arm, source, spec, threshold, private_bench, root):
    root.mkdir()
    workspace = root / "agent"
    bundle = workspace / "bundle/input"
    bundle.mkdir(parents=True)
    (workspace / "output").mkdir()
    (workspace / "exchange").mkdir()
    (bundle / FILE).write_text(source)
    (bundle / "challenge.json").write_text(json.dumps({"case": CASE, "requirements": REQUIREMENTS}))
    shutil.copyfile(BENCH, bundle / "tb.sv")
    shutil.copyfile(Path(__file__).with_name("v23_public_client.py"), workspace / "probe.py")
    trusted = root / "trusted"
    trusted.mkdir()
    cli = discover_codex()
    auth = Path.home() / ".codex/auth.json"
    home, codex_home = fresh_home(cli, workspace, trusted, auth)
    env = clean_environment(home, codex_home)
    probes = PublicCalls(workspace / "exchange", BENCH, source, trusted, probe=probe, patch=apply_candidate)
    result = {"case": CASE, "split": "DEVELOPMENT", "arm": arm, "status": "NOT_RUN",
              "model_stages": [], "candidates": [], "selected_sha256": None,
              "protocol_sha256": threshold, "initial_checks": 0, "extra_checks": 0}
    started = time.monotonic()
    deadline = started + LIMIT.wall_seconds
    try:
        result["isolation"] = sandbox_probe(cli, workspace, env, [auth, codex_home / "auth.json", private_bench])
        if result["isolation"]["status"] != "PASS":
            result["status"] = "INFRA_ERROR"
            return
        baseline = probe(BENCH, source, trusted / "seed")
        result["initial_checks"] = 1
        if baseline["status"] != "FUNCTIONAL_FAIL":
            result["status"] = "INFRA_ERROR"
            return
        hint = evidence(trusted / "seed", spec, baseline) if arm in "CD" else None
        if arm == "D":
            semantic_seed = check_candidate(spec, source, trusted / "semantic-seed")
            result["extra_checks"] = 1
            hint["automatic_plan"] = semantic_seed["simulation"].get("failures", [])[:3]
            hint["checker_localization"] = [
                {"rule_id": item["rule_id"], "first_violation": item["evidence"].get("first_violation")}
                for item in semantic_seed["simulation"].get("findings", [])
            ]
        prompt = GUIDANCE + REQUIREMENTS
        if hint:
            prompt += "\nPublic evidence: " + json.dumps(hint)
        meter = result["model_stages"]
        if arm != "A":
            plan, info = stage(cli, workspace, env, PLANNER,
                               compact_plan_input(REQUIREMENTS, {FILE: source}, hint),
                               deadline, probes, trusted / "planner.jsonl", tool_free=True)
            meter.append(info)
            prompt += "\nPlanner handoff:\n" + plan[:2400]
        budget = remaining_budget(meter)
        if budget is None:
            result["status"] = "OVER_BUDGET"
            return
        answer, info = stage(cli, workspace, env, EXECUTOR, prompt, deadline, probes,
                             trusted / "executor.jsonl", budget=budget)
        meter.append(info)
        viable = []
        seen = {sha256(source.encode())}
        for index, candidate in enumerate(parse_candidates(answer), 1):
            fresh_limit = 2 if arm == "D" else 1
            if probes.count + result["initial_checks"] + result["extra_checks"] + result.get("selection_checks", 0) + fresh_limit > LIMIT.simulations:
                break
            item = {"slot": index, "source": "sol"}
            result["candidates"].append(item)
            try:
                rtl = apply_candidate(source, candidate["edits"])
                require_rtl(rtl)
            except (KeyError, ValueError, TypeError):
                item["status"] = "INVALID"
                continue
            digest = sha256(rtl.encode())
            item["rtl_sha256"] = digest
            if digest in seen:
                item["status"] = "DUPLICATE"
                continue
            seen.add(digest)
            work = trusted / f"candidate-{index}"
            base = probe(BENCH, rtl, work)
            item["status"] = base["status"]
            result["selection_checks"] = result.get("selection_checks", 0) + 1
            if base["status"] != "PASS":
                continue
            if arm == "D":
                checker = check_candidate(spec, rtl, trusted / f"checker-{index}")
                item["semantic_pass"] = checker["passed"]
                result["extra_checks"] += 1
                if not checker["passed"]:
                    continue
            viable.append((len(candidate["edits"]), index, digest, rtl))
        if time.monotonic() > deadline:
            result["status"] = "TIMEOUT"
        elif viable:
            _, slot, digest, selected = min(viable)
            (root / "frozen.sv").write_text(selected)
            result.update(status="PUBLIC_PASS", selected_sha256=digest, selected_slot=slot)
        else:
            result["status"] = "FUNCTIONAL_FAIL"
    except StageError as error:
        result["model_stages"].append(error.receipt)
        result["status"] = error.status
    except (OSError, ValueError) as error:
        result.update(status="INFRA_ERROR", reason=f"{type(error).__name__}: {error}")
    finally:
        result["gateway_checks"] = probes.count
        result["wall_seconds"] = round(time.monotonic() - started, 6)
        result["token_usage"] = sum(s[k] for s in result["model_stages"] for k in ("input_tokens", "output_tokens")) if all(
            type(s[k]) is int for s in result["model_stages"] for k in ("input_tokens", "output_tokens")) else None
        write_json(root / "result.json", result)
        shutil.rmtree(home)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=tuple(ARMS), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--private-bench", type=Path, required=True)
    args = parser.parse_args()
    if not args.private_bench.is_file():
        parser.error("an evaluator-owned bench is required for the isolation canary")
    spec, cases, *_ = load_cohort(EXAMPLE / "study-corpus.json")
    protocol = json.loads(args.protocol.read_text())
    if (protocol["case"] != CASE or protocol["budgets"] != vars(LIMIT)
            or protocol["source_hash"] != sha256(cases["replace_at_full"].encode())
            or protocol["public_bench_hash"] != sha256(BENCH.read_bytes())
            or protocol["independent_bench_hash"] != sha256(args.private_bench.read_bytes())
            or protocol["requirements_hash"] != sha256(REQUIREMENTS.encode())):
        raise ValueError("preregistration mismatch")
    run_arm(args.arm, cases["replace_at_full"], spec, sha256(args.protocol.read_bytes()),
            args.private_bench.resolve(), args.out.resolve())


if __name__ == "__main__":
    main()
