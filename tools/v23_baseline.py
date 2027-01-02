"""Run V2.3's matched native, orchestrated, and hybrid development arms."""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

from runtime.isolation import clean_environment, fresh_home, sandbox_probe
from runtime.model_adapter import command, discover_codex
from runtime.orchestration import EXECUTOR, PLANNER
from runtime.telemetry import Budget, Telemetry
from tools.axis_repair_arms import mix
from tools.axis_repair_pilot import parse_candidates
from tools.axis_v19_source import generate_rules
from tools.hwe_ibex_pilot import read_public_rtl
from tools.ibex_prefetch_experiment import (
    BENCH, FILES, HEADER, IMAGE, apply_edits, public_probe, rule_proposals, select_arm, write_packet,
)


LIMIT = Budget(tokens=350_000, tool_calls=50, simulations=8, wall_seconds=420)
GATEWAY_LIMIT = 3
MAX_STAGES = 2
MAX_HANDOFF_BYTES = 2_400
CASE = "lowRISC/ibex:pr-907"
GUIDANCE = """Work only from bundle/input. The two RTL files and author problem statement
are public. Read and use them with local shell tools. Hidden fixtures are unavailable.
The same public simulation gateway is available to all stages. To test a candidate,
write its edits array to output/probe.json and run
    python3 probe.py output/probe.json
Each edit has file (the basename of one supplied RTL file), line (1-based),
old (original line trimmed), and new (one replacement line trimmed). At most
four line edits per file. Do not change the files or testbench in bundle/input.
Return no more than three candidates. The final response for a candidate-producing
stage is a JSON object with a candidates list, each entry with its edits array.
"""


class PublicCalls:
    def __init__(self, exchange, public, sources, work, *, probe=public_probe, patch=apply_edits):
        self.exchange, self.public, self.sources, self.work = exchange, public, sources, work
        self.handled = set()
        self.count = 0
        self.probe = probe
        self.patch = patch

    def poll(self):
        for request in sorted(self.exchange.glob("*.request")):
            if request.name in self.handled or not re.fullmatch(r"[0-9a-f]{32}\.request", request.name):
                continue
            self.handled.add(request.name)
            try:
                fd = os.open(request, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise ValueError("regular request required")
                    edits = json.loads(stream.read(8192))
                if self.count >= GATEWAY_LIMIT:
                    raise ValueError("public request limit reached")
                candidate = self.patch(self.sources, edits)
                self.count += 1
                receipt = self.probe(self.public, candidate, self.work / f"request-{self.count}")
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                receipt = {"status": "REJECTED", "reason": type(error).__name__}
            tmp = self.work / f"{request.stem}.reply"
            tmp.write_text(json.dumps(receipt))
            tmp.replace(self.exchange / f"{request.stem}.reply")


class StageError(ValueError):
    def __init__(self, status, receipt):
        super().__init__(f"stage {status}: {receipt['budget_violation'] or receipt['exit_code']}")
        self.status = status
        self.receipt = receipt


def stage(cli, workspace, env, settings, prompt, deadline, gateway, output, *,
          budget=LIMIT, tool_free=False):
    model, effort, _ = settings
    meter = Telemetry(budget)
    started = time.monotonic()
    initial_probes = gateway.count
    stopped = None
    argv = command(cli, workspace, model, effort, "-")
    if tool_free:
        argv[-1:-1] = ["--disable", "shell_tool", "--disable", "unified_exec"]
    with output.open("w+") as events, output.with_suffix(".stderr").open("w") as errors:
        process = subprocess.Popen(argv, cwd=workspace,
                                   env=env, stdin=subprocess.PIPE, stdout=events, stderr=errors,
                                   text=True)
        try:
            process.stdin.write(prompt)
            process.stdin.close()
            while process.poll() is None:
                if time.monotonic() >= deadline:
                    stopped = "TIMEOUT"
                    break
                gateway.poll()
                time.sleep(0.05)
        except BrokenPipeError:
            stopped = "MODEL_UNAVAILABLE"
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        events.seek(0)
        answer = None
        for line in events:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                meter.failed = True
                continue
            meter.consume(event)
            if event.get("type") == "item.completed" and event.get("item", {}).get("type") == "agent_message":
                answer = event["item"]["text"]
    # JSONL transcripts can contain internal model artifacts; retain the reduced result only.
    output.unlink()
    receipt = {**meter.record(time.monotonic() - started), "model": model, "effort": effort,
               "exit_code": process.returncode, "prompt_bytes": len(prompt.encode()),
               "remaining_token_ceiling_at_start": budget.tokens,
               "public_probes": gateway.count - initial_probes, "tool_free": tool_free}
    receipt.pop("session_id")
    receipt["tool_budget_enforcement"] = "post_stage"
    if stopped:
        raise StageError(stopped, receipt)
    if meter.violation in {"TOKEN_BUDGET", "TOOL_BUDGET"}:
        raise StageError("OVER_BUDGET", receipt)
    if (process.returncode or not answer or not meter.completed or meter.failed or meter.violation
            or type(meter.input_tokens) is not int or type(meter.output_tokens) is not int
            or type(receipt["tool_calls"]) is not int or (tool_free and meter.calls)):
        raise StageError("MODEL_UNAVAILABLE", receipt)
    return answer, receipt


def compact_plan_input(issue, sources, feedback):
    return (
        "Analyze this public RTL repair from the supplied material. Return a concise technical "
        f"handoff under {MAX_HANDOFF_BYTES} UTF-8 bytes, with the causal logic, exact file/line anchors, "
        "one preferred repair, and behaviors to preserve. Do not call tools. The executor can read "
        "the original RTL and run its normal public verification.\n"
        + json.dumps({"public_issue": issue, "public_evidence": feedback,
                      "line_numbered_RTL": {
                          name: "\n".join(f"{line}: {text}" for line, text in enumerate(source.splitlines(), 1))
                          for name, source in sources.items()}}, ensure_ascii=False, separators=(",", ":"))
    )


def remaining_budget(stages):
    tokens = sum(s[k] for s in stages for k in ("input_tokens", "output_tokens"))
    calls = sum(s["tool_calls"] for s in stages)
    if tokens >= LIMIT.tokens or calls >= LIMIT.tool_calls:
        return None
    return Budget(LIMIT.tokens - tokens, LIMIT.tool_calls - calls,
                  LIMIT.simulations, LIMIT.wall_seconds)


def agent_arm(name, cli, public, sources, work, issue, *, feedback=None, retry=True,
              compact_planner=False):
    work.mkdir()
    workspace = work / "agent"
    private = work / "harness"
    private.mkdir()
    bundle = workspace / "bundle/input"
    bundle.mkdir(parents=True)
    (workspace / "output").mkdir()
    (workspace / "exchange").mkdir()
    for name_in in FILES:
        (bundle / name_in).write_text(sources[name_in])
    (bundle / "issue.md").write_text(issue)
    (bundle / "challenge.json").write_text(json.dumps({"case": CASE, "editable": FILES}))
    shutil.copyfile(BENCH, bundle / "bench.sv")
    shutil.copyfile(Path(__file__).with_name("v23_public_client.py"), workspace / "probe.py")
    auth = Path.home() / ".codex/auth.json"
    home, codex = fresh_home(cli, workspace, private, auth)
    env = clean_environment(home, codex)
    isolation = sandbox_probe(cli, workspace, env, [auth, codex / "auth.json",
                                                     public.parent / "private/reference/rtl" / FILES[0]])
    if isolation["status"] != "PASS":
        return [], {"status": "BLOCKED", "isolation": isolation}
    gateway = PublicCalls(workspace / "exchange", public, sources, private)
    start = time.monotonic()
    deadline = start + LIMIT.wall_seconds
    stages = []
    proposals = []
    problem = GUIDANCE + "\nPublic issue:\n" + issue
    if feedback is not None:
        (bundle / "feedback.json").write_text(json.dumps(feedback, indent=2) + "\n")
        problem += "\nRead bundle/input/feedback.json for the prior public failure. Return edits against the original RTL."
    try:
        if name == "A" or name in {"F0", "F1", "F2"}:
            answer, data = stage(cli, workspace, env, EXECUTOR, problem, deadline, gateway,
                                 private / "native-first.jsonl")
            stages.append(data)
            proposals = parse_candidates(answer)
            if not proposals and retry:
                answer, data = stage(cli, workspace, env, EXECUTOR, problem + "\nReturn a candidate if possible.",
                                     deadline, gateway, private / "native-retry.jsonl")
                stages.append(data)
                proposals = parse_candidates(answer)
        elif compact_planner:
            plan, data = stage(cli, workspace, env, PLANNER, compact_plan_input(issue, sources, feedback),
                               deadline, gateway, private / "planner.jsonl", tool_free=True)
            data["handoff_bytes"] = len(plan.encode())
            if data["handoff_bytes"] > MAX_HANDOFF_BYTES:
                # Do not cut an instruction or RTL anchor midway through the handoff.
                raise StageError("HANDOFF_LIMIT", data)
            stages.append(data)
            remaining = remaining_budget(stages)
            if remaining is None:
                return [], {"status": "OVER_BUDGET", "reason": "planner exhausted shared budget",
                            "model_stages": stages, "tokens": data["input_tokens"] + data["output_tokens"],
                            "model_sessions": 1, "public_tool_simulations": gateway.count,
                            "isolation": isolation, "wall_seconds": round(time.monotonic() - start, 3)}
            answer, data = stage(cli, workspace, env, EXECUTOR,
                                 problem + "\nUse the plan to inspect targeted RTL ranges. "
                                 "Run public probes when useful and submit as soon as you have a supported candidate."
                                 "\nPlanner handoff:\n" + plan,
                                 deadline, gateway, private / "executor.jsonl", budget=remaining)
            stages.append(data)
            proposals = parse_candidates(answer)
        else:
            plan, data = stage(cli, workspace, env, PLANNER, problem + "\nReturn a technical plan for the executor.",
                               deadline, gateway, private / "planner.jsonl")
            stages.append(data)
            answer, data = stage(cli, workspace, env, EXECUTOR, problem + "\nPlanner handoff:\n" + plan,
                                 deadline, gateway, private / "executor.jsonl")
            stages.append(data)
            proposals = parse_candidates(answer)
        tokens = sum(s[k] for s in stages for k in ("input_tokens", "output_tokens"))
        calls = sum(s["tool_calls"] for s in stages)
        status = "ELIGIBLE" if tokens <= LIMIT.tokens and calls <= LIMIT.tool_calls else "OVER_BUDGET"
        return proposals if status == "ELIGIBLE" else [], {
            "status": status, "model_stages": stages, "tokens": tokens, "tool_calls": calls,
            "model_sessions": len(stages), "public_tool_simulations": gateway.count, "isolation": isolation,
            "wall_seconds": round(time.monotonic() - start, 3),
        }
    except StageError as error:
        stages.append(error.receipt)
        usage = [stage[key] for stage in stages for key in ("input_tokens", "output_tokens")]
        return [], {"status": error.status, "reason": str(error), "model_stages": stages,
                    "tokens": sum(usage) if all(type(value) is int for value in usage) else None,
                    "model_sessions": len(stages), "public_tool_simulations": gateway.count,
                    "isolation": isolation, "wall_seconds": round(time.monotonic() - start, 3)}
    except (OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        status = "TIMEOUT" if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)) else "BLOCKED"
        return [], {"status": status, "reason": str(error), "model_stages": stages,
                    "public_tool_simulations": gateway.count, "isolation": isolation,
                    "wall_seconds": round(time.monotonic() - start, 3)}
    finally:
        shutil.rmtree(home)


def run(args):
    out = args.out.resolve()
    out.mkdir()
    case = next(row for line in args.dataset.read_text().splitlines()
                if (row := json.loads(line))["number"] == 907 and row["repo"] == "ibex")
    public = out / "public"
    public.mkdir()
    reference = out / "private/reference"
    (reference / "rtl").mkdir(parents=True)
    sources = {f: read_public_rtl(args.label, IMAGE, f"rtl/{f}") for f in FILES}
    for f, src in sources.items():
        (public / f).write_text(src)
        (reference / "rtl" / f).write_text(src)
    (public / HEADER).write_text(read_public_rtl(args.label, IMAGE, f"vendor/lowrisc_ip/prim/rtl/{HEADER}"))
    subprocess.run(["git", "apply", *[f"--include=rtl/{f}" for f in FILES]], cwd=reference,
                   input=case["fix_patch"], text=True, check=True)
    controls = {
        "buggy": public_probe(public, sources, out / "buggy"),
        "reference": public_probe(public, {f: (reference / "rtl" / f).read_text() for f in FILES},
                                  out / "reference"),
    }
    if [v["status"] for v in controls.values()] != ["FAIL", "PASS"]:
        raise ValueError("public controls failed")
    rule_start = time.monotonic()
    rules = list(rule_proposals(generate_rules(public, out, args.v19_dependencies.resolve(),
                                              packet_writer=write_packet, reference=FILES[0], buggy=FILES[0],
                                              reference_case=reference / "rtl")))
    rule_seconds = time.monotonic() - rule_start
    cli = discover_codex()
    sessions = {}
    streams = {}
    for name in ("A", "B"):
        print("V2.3 running", name, flush=True)
        proposals, receipt = agent_arm(name, cli, public, sources, out / f"session-{name}", case["problem_statement"])
        sessions[name] = receipt
        streams[name] = [("llm", item.get("edits") if isinstance(item, dict) else None) for item in proposals]
    arms = {}
    for name, stream in (("A", streams["A"]), ("B", streams["B"]),
                         ("C", mix(rules, streams["B"]) if sessions["B"]["status"] == "ELIGIBLE" else [])):
        arms[name] = select_arm(public, sources, out / name, stream)
    # Rule generation ran two qualification/observation simulations. Debit them to C.
    arms["C"]["rule_source_simulations"] = 2
    for name in arms:
        metered = sessions["B" if name == "C" else name]
        attempts = sum("probe" in entry for entry in arms[name]["attempts"])
        simulation_cost = metered.get("public_tool_simulations", 0) + attempts + (2 if name == "C" else 0)
        arms[name]["public_simulations"] = simulation_cost
        timing = metered.get("wall_seconds", 0) + (rule_seconds if name == "C" else 0)
        if simulation_cost > LIMIT.simulations or timing > LIMIT.wall_seconds:
            arms[name]["budget_status"] = "OVER_BUDGET"
            arms[name]["selected"] = None
            (out / name / "patches.jsonl").unlink(missing_ok=True)
        else:
            arms[name]["budget_status"] = metered["status"]
    report = {"case": CASE, "cohort": "development", "budget": vars(LIMIT),
              "max_model_sessions": MAX_STAGES, "bench_sha256": hashlib.sha256(BENCH.read_bytes()).hexdigest(),
              "controls": controls, "sessions": sessions, "rule_source_seconds": round(rule_seconds, 3),
              "arms": arms}
    (out / "selection.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--v19-dependencies", type=Path, required=True)
    parser.add_argument("--label", required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
