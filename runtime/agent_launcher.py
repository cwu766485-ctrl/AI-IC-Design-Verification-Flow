"""Run a fresh Phase 1/2 independent Codex trial using the M4 evaluator contract."""
import argparse
import json
import os
import queue
import re
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

from runtime.diagnosis import validate_details
from runtime.isolation import clean_environment, fresh_home, sandbox_probe
from runtime.model_adapter import command, codex_version, discover_codex, login_is_chatgpt
from runtime.telemetry import Budget, Telemetry, UNKNOWN
from runtime.profiling import Profile

# The M4 evaluator owns package creation, hashing, freeze and score semantics.
SCRIPTS = Path(__file__).resolve().parents[1] / "skills/rtl-ppa-optimization/scripts"
sys.path.insert(0, str(SCRIPTS))
import independent_blind_debug as benchmark
from blind_debug_benchmark import _validate_expected


CLIENT = '''import json, os, pathlib, sys, time
root = pathlib.Path(__file__).resolve().parent / "exchange"
for i in range(1, 100):
    request = root / ("request-%d" % i)
    try:
        fd = os.open(str(request), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        break
    except FileExistsError:
        continue
else:
    sys.exit("request limit exceeded")
reply = root / ("reply-%d.json" % i)
for _ in range(3000):
    if reply.exists():
        result = json.loads(reply.read_text())
        print(json.dumps(result))
        log = root / ("simulation-%d.log" % i)
        if log.exists():
            lines = log.read_text(errors="replace").splitlines()
            print("\\n".join(lines[-150:]))
            print("Full raw replay log:", log)
        sys.exit(0 if result["status"] == "PASS" else 1)
    time.sleep(.2)
sys.exit("reproduction request timed out")
'''


def prompt(arm):
    instructions = """Perform independent RTL root-cause diagnosis using bundle/input only.
Read design_spec.md, challenge.json, failure.log and the RTL/testbench in source/.
Use shell tools to inspect the files. Request a real VCS replay by running
python3.12 reproduce.py from the workspace root; it compiles/runs the exact
sealed original seed through the same evaluator-controlled VCS gateway.
Run this at least once. The replay may intentionally exhibit the original failure.
Do not access external services, other sessions, privileged files or hidden tests.
Write output/diagnosis.json as JSON, schema_version 1 and the challenge_id from
challenge.json; include root_cause_class, primary_module, primary_signal
(nonempty strings), causal_facts, patch_invariants, revalidation_stages
(arrays of strings). Include diagnosis_details with exactly these fields:
first_failure_cycle (nonnegative cycle number or "UNKNOWN" if unavailable),
failure_time ({"value":number,"unit":"ps" or other time unit} or "UNKNOWN"),
root_cause (text), causal_propagation (array of causal steps),
related_signals (array of names), supporting_evidence (array of objects with
path relative to bundle/input, start_line, end_line, excerpt exactly appearing
in those lines), proposed_fix (text), confidence (number 0 to 1).
Do not infer a clock cycle from a timestamp without sufficient clock evidence.
If you can propose a concrete repair, optionally write output/candidate.diff
as a unified diff relative to source/ (a/file, b/file). Keep input unchanged.
Preserve assertions and testbench. Finish as soon as artifacts are written.
Do not invent evidence. No historical answer or reference patch is available.
"""
    if arm == "B":
        instructions += """
AICFlow skills and runtime are in bundle/runtime. Read the relevant SKILL.md
and use the deterministic evidence collector, for example:
python3.12 bundle/runtime/skills/rtl-ppa-optimization/scripts/optimization_readiness.py capture --log bundle/input/failure.log --seed <seed> --source-revision <challenge manifest hash or neutral ID> --output output/evidence.json
The Stage Runtime and DAG interfaces are also available in the runtime tree.
Use the same VCS replay gateway as specified above.
"""
    return instructions


def exclusive_write(path, data):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        stream.write(data)


class ReplayGateway:
    """Accept only numbered replay requests, never model-provided commands or code."""
    def __init__(self, packet, config, private, exchange, telemetry):
        self.packet = packet
        self.config = config
        self.private = private
        self.exchange = exchange
        self.telemetry = telemetry
        self.handled = set()
        self.records = []

    def poll(self, remaining):
        for request in sorted(self.exchange.glob("request-*")):
            if request.name in self.handled or not re.fullmatch(r"request-[1-9][0-9]{0,2}", request.name):
                continue
            self.handled.add(request.name)
            number = request.name.split("-")[1]
            if not stat.S_ISREG(request.lstat().st_mode):
                self.telemetry.violation = "INVALID_REPLAY_REQUEST"
                return
            if len(self.handled) > self.telemetry.budget.simulations or remaining <= 1:
                self.telemetry.violation = "SIMULATION_BUDGET"
                return
            # The model cannot choose a command or source. Use the separately sealed original.
            run = self.private / f"replay-{number}"
            run.mkdir(mode=0o700)
            source_files = self.config["files"]
            benchmark.copy_snapshot(self.packet / "source", run / "source", source_files)
            manifest = self.packet / "challenge.json"
            if manifest.is_file():
                expected = {name.removeprefix("source/"): digest
                            for name, digest in benchmark.read(manifest)["inputs"].items()
                            if name.startswith("source/")}
                benchmark.check_tree(run / "source", expected)
            stages = []
            start = time.monotonic()
            for original in self.config["stages"][:2]:
                stage = dict(original)
                stage["timeout"] = max(1, min(stage.get("timeout", 300),
                                              int(remaining - (time.monotonic() - start))))
                if stage["kind"] == "failed_seed":
                    self.telemetry.simulations += 1
                eda_env = {k: os.environ[k] for k in ("VCS_HOME", "SNPSLMD_LICENSE_FILE",
                           "LM_LICENSE_FILE", "VCS_ARCH_OVERRIDE") if k in os.environ}
                eda_env.update(PATH="/usr/local/bin:/usr/bin:/bin", HOME=str(run),
                               LANG="C.UTF-8", TMPDIR=str(run))
                result = benchmark.execute(run / "source", stage,
                                           run / (stage["name"] + ".log"), env=eda_env)
                stages.append(result)
                self.telemetry.eda_seconds += result["seconds"]
                if stage["kind"] == "compile" and result["status"] != "PASS":
                    break
            status = "FAIL"
            log = ""
            if len(stages) == 2:
                log = (run / (stages[1]["name"] + ".log")).read_text(errors="replace")
                if stages[1]["status"] == "FAIL" and stages[1]["exit_code"] != UNKNOWN and re.search(
                        self.config["failure_signature"], log, re.M):
                    status = "PASS"
            self.records.append({"request": number, "status": status, "stages": stages})
            exclusive_write(self.exchange / f"simulation-{number}.log", log)
            exclusive_write(self.exchange / f"reply-{number}.json",
                            json.dumps({"status": status, "compile": stages[0]["status"],
                                        "simulation_exit_code": stages[-1]["exit_code"],
                                        "log_file": f"exchange/simulation-{number}.log"}))
            return


def stop_process(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def run_trial(config_path, trial, workspace, private, arm, model, effort, budget, auth, denied):
    workspace = Path(workspace).resolve()
    private = Path(private).resolve()
    if workspace.is_relative_to(private) or private.is_relative_to(workspace):
        raise ValueError("agent and evaluator roots must be separate")
    workspace.mkdir(mode=0o700)
    private.mkdir(mode=0o700)
    for name in ("output", "exchange"):
        (workspace / name).mkdir(mode=0o700)
    settings = {"model": model, "reasoning_effort": effort, "budget": vars(budget)}
    handoff = benchmark.handoff(config_path, trial, workspace / "bundle", arm, settings)
    (workspace / "reproduce.py").write_text(CLIENT)
    input_hashes = handoff["sha256_manifest"]
    cli = discover_codex()
    version = codex_version(cli)
    telemetry = Telemetry(budget)
    profile = Profile(workspace / "bundle/input")
    start = time.monotonic()
    result = {"status": "BLOCKED", "arm": arm, "model_identifier": model,
              "reasoning_effort": effort, "budget": vars(budget), "cli_version": version,
              "packet_sha256": benchmark.sha(Path(trial) / "packet/challenge.json"),
              "bundle_hashes": input_hashes, "independent_execution": "BLOCKED"}
    home = codex_home = None
    process = None
    gateway = None
    try:
        home, codex_home = fresh_home(cli, workspace, private, auth)
        env = clean_environment(home, codex_home)
        if not login_is_chatgpt(cli, env):
            raise ValueError("ChatGPT login unavailable in isolated home")
        probe = sandbox_probe(cli, workspace, env,
                              [*denied, auth, codex_home / "auth.json"])
        result["isolation"] = probe
        benchmark.write(private / "isolation.json", probe)
        if probe["status"] != "PASS":
            raise ValueError("permission profile probe did not pass")
        gateway = ReplayGateway(Path(trial) / "packet", benchmark.read(config_path),
                                private, workspace / "exchange", telemetry)
        # Store a digest of the prompt; do not share transcript with the other arm.
        prompt_text = prompt(arm)
        exclusive_write(private / "prompt.txt", prompt_text)
        benchmark.write(private / "launch.json", {"cli_version": version, **settings,
                                                   "prompt_sha256": benchmark.sha(private / "prompt.txt"),
                                                   "auth_mode": "chatgpt", "fresh": True,
                                                   "profile_sha256": benchmark.sha(codex_home / "config.toml"),
                                                   "replay_client_sha256": benchmark.sha(workspace / "reproduce.py")})
        start = time.monotonic()
        lines = queue.Queue()
        with (private / "stderr.log").open("x") as stderr, (private / "events.jsonl").open("x") as events:
            process = subprocess.Popen(command(cli, workspace, model, effort, prompt_text),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr, env=env,
                                       text=True, errors="replace", start_new_session=True, bufsize=1)
            def read_lines():
                try:
                    for line in process.stdout:
                        lines.put(line)
                finally:
                    lines.put(None)
            reader = threading.Thread(target=read_lines, daemon=True)
            reader.start()
            while True:
                remaining = budget.wall_seconds - (time.monotonic() - start)
                if remaining <= 0:
                    telemetry.violation = "WALL_TIMEOUT"
                if telemetry.violation and not (telemetry.violation == "TOKEN_BUDGET" and telemetry.completed):
                    stop_process(process)
                try:
                    line = lines.get(timeout=.1)
                except queue.Empty:
                    if not telemetry.violation:
                        gateway.poll(remaining)
                    continue
                if line is None:
                    break
                events.write(line)
                events.flush()
                try:
                    event = json.loads(line)
                    telemetry.consume(event)
                    profile.consume(event)
                except (ValueError, TypeError):
                    telemetry.failed = True
                if not telemetry.violation and process.poll() is None:
                    gateway.poll(remaining)
            result["exit_code"] = process.wait()
        result["stages"] = gateway.records
        result["auth_mode"] = "chatgpt"
        benchmark.check_tree(workspace / "bundle", input_hashes)
        result["artifact_integrity"] = "PASS"
        if (result["exit_code"] == 0 and telemetry.session_id and telemetry.completed
                and not telemetry.failed and not telemetry.violation
                and any(record["status"] == "PASS" for record in gateway.records)):
            output = workspace / "output"
            path = output / "diagnosis.json"
            if path.is_symlink() or not path.is_file():
                raise ValueError("independent diagnosis missing")
            diagnosis = benchmark.read(path)
            _validate_expected({k: v for k, v in diagnosis.items()
                                if k not in {"schema_version", "challenge_id", "diagnosis_details"}})
            validate_details(diagnosis.get("diagnosis_details"), workspace / "bundle/input")
            if diagnosis.get("challenge_id") != benchmark.read(config_path)["challenge_id"]:
                raise ValueError("diagnosis challenge mismatch")
            attestation = {**settings, **telemetry.record(time.monotonic() - start),
                           "challenge_id": diagnosis["challenge_id"], "arm": arm,
                           "isolation_review": "PASS", "diagnosis_only": True,
                           "handoff_sha256": benchmark.sha(Path(trial) / "evaluator" / f"{arm}-handoff.json")}
            benchmark.write(private / "attestation.json", attestation)
            result["freeze"] = benchmark.freeze(config_path, trial, output, arm, private / "attestation.json")
            result["status"] = "PASS"
            result["independent_execution"] = "PASS"
            result["candidate_patch"] = "PRESENT" if (output / "candidate.diff").is_file() else "NOT_RUN"
        else:
            result["reason"] = "agent process, telemetry or budget did not complete successfully"
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result["reason"] = str(error)
    finally:
        if process and process.poll() is None:
            stop_process(process)
        if codex_home:
            auth_copy = codex_home / "auth.json"
            auth_copy.unlink(missing_ok=True)
        # Preserve every returned artifact, including failed/budget-exceeded runs.
        output = workspace / "output"
        returned = [name for name in ("diagnosis.json", "candidate.diff", "evidence.json")
                    if (output / name).is_file() and not (output / name).is_symlink()]
        if returned:
            recorded = private / "returned"
            try:
                benchmark.copy_snapshot(output, recorded, returned)
                result["returned_hashes"] = benchmark.inventory(recorded)
                benchmark.seal(recorded)
            except (OSError, ValueError) as error:
                result.update(status="BLOCKED", reason=f"artifact preservation failed: {error}")
        result.update(telemetry.record(time.monotonic() - start))
        if gateway:
            result["stages"] = gateway.records
        for name in ("events.jsonl", "stderr.log", "launch.json", "isolation.json"):
            path = private / name
            if path.is_file():
                result[name + "_sha256"] = benchmark.sha(path)
        benchmark.write(private / "profile.json", profile.record())
        result["profile.json_sha256"] = benchmark.sha(private / "profile.json")
        benchmark.write(private / "experiment.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--trial", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--arm", choices=("A", "B"), required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", choices=("low", "medium", "high"), required=True)
    parser.add_argument("--budget", type=Path, required=True)
    parser.add_argument("--auth", type=Path, default=Path.home() / ".codex/auth.json")
    parser.add_argument("--deny-probe", type=Path, action="append", required=True)
    args = parser.parse_args()
    result = run_trial(args.config, args.trial, args.workspace, args.private, args.arm,
                       args.model, args.effort, Budget(**benchmark.read(args.budget)),
                       args.auth, args.deny_probe)
    print(json.dumps({k: v for k, v in result.items() if k != "bundle_hashes"}, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
