"""Run the public FIFO plan on Icarus or VCS and retain local evidence."""

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from runtime.disk_guard import DiskGuardError, MIN_FREE_BYTES, check_space, stop_group
from runtime.fifo_plan import (OBSERVED, TAPS, UnsupportedFIFO, build_plan, elaborate,
                               json_bytes, render_bench, require_rtl, sha256)
from runtime.hardware_checkers import admission, sampled

TIMEOUT_SECONDS = 60
MAX_LOG_BYTES = 2_000_000


def check_disk(root):
    root = Path(root)
    if shutil.disk_usage(root).free < MIN_FREE_BYTES:
        raise DiskGuardError(f"{root} has less than {MIN_FREE_BYTES:,} bytes free")
    if sys.platform == "win32":
        check_space(Path("F:/"))
    elif os.path.ismount("/mnt/f"):
        check_space(Path("/mnt/f"))


def write_json(path, document):
    path.write_text(json_bytes(document).decode() + "\n", encoding="utf-8")


def _launch(root, phase, command):
    check_disk(root)
    log = root / f"{phase}.log"
    record = {"argv": command, "log": log.name, "status": "failed", "launched": False}
    if "/" not in command[0] and not shutil.which(command[0]):
        record.update(status="unavailable", reason=f"{command[0]} unavailable")
        return record

    # Keep full tool output local. Only structured public observations feed repair.
    start = time.monotonic()
    deadline = start + TIMEOUT_SECONDS
    rss = root / f"{phase}.rss-kib"
    timer = Path("/usr/bin/time")
    measured = [str(timer), "-f", "%M", "-o", str(rss), "--", *command] if timer.is_file() else command
    try:
        with log.open("wb") as output:
            process = subprocess.Popen(
                measured, cwd=root, stdout=output, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True,
            )
            record["launched"] = True
            try:
                while True:
                    check_disk(root)
                    if log.stat().st_size > MAX_LOG_BYTES:
                        record["reason"] = "tool output limit"
                        stop_group(process)
                        return record
                    if time.monotonic() >= deadline:
                        record["reason"] = "tool timeout"
                        stop_group(process)
                        return record
                    try:
                        record["returncode"] = process.wait(timeout=0.1)
                    except subprocess.TimeoutExpired:
                        continue
                    if log.stat().st_size > MAX_LOG_BYTES:
                        record["reason"] = "tool output limit"
                    elif record["returncode"] == 0:
                        record["status"] = "passed"
                    break
            except BaseException:
                stop_group(process)
                raise
    except (OSError, DiskGuardError) as error:
        record["reason"] = type(error).__name__
        record["status"] = "tool_error"
    finally:
        record["wall_seconds"] = round(time.monotonic() - start, 6)
        try:
            record["peak_rss_kib"] = int(rss.read_text().splitlines()[-1])
        except (OSError, IndexError, ValueError):
            record["peak_rss_kib"] = None
    if phase == "compile" and record["status"] == "failed" and log.is_file():
        with log.open("rb") as output:
            message = output.read(MAX_LOG_BYTES)
        if b"Failed to obtain license" in message or b"Cannot connect to the license server" in message:
            record.update(status="unavailable", reason="simulator license unavailable")
    return record


def run_bench(root, tool, *, top="aic_fifo_tb"):
    """Compile and execute a local bench saved as tb.sv beside dut.sv."""
    if tool == "iverilog":
        compile_cmd = ["iverilog", "-g2012", "-s", top, "-o", "simv", "dut.sv", "tb.sv"]
        sim_cmd = ["vvp", "simv"]
    elif tool == "vcs":
        compile_cmd = ["vcs", "-full64", "-sverilog", "-timescale=1ns/1ps", "-top", top,
                       "-o", "simv", "dut.sv", "tb.sv"]
        sim_cmd = ["./simv"]
    else:
        raise ValueError("expected iverilog or vcs")
    available = tool != "iverilog" or shutil.which("vvp") is not None
    if not available:
        return {"status": "unavailable", "reason": "vvp unavailable", "launched": False}, None
    compile_result = _launch(root, "compile", compile_cmd)
    simulation = _launch(root, "simulation", sim_cmd) if compile_result["status"] == "passed" else None
    return compile_result, simulation


OBS_LINE = re.compile(r"AIC_FIFO (\d+) ([01xz]+) ([01xz]+) ([01xz]+) ([01xz]+) ([01xz]+) ([01xz]+)",
                      re.IGNORECASE)


def observe(log, plan):
    samples = []
    failures = []
    bad_cycles = set()
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("AIC_FIFO"):
            continue
        match = OBS_LINE.fullmatch(line)
        if not match:
            return samples, [{"reason": "malformed observation", "cycle": len(samples)}], bad_cycles, False
        try:
            cycle = int(match[1])
        except ValueError:
            return samples, [{"reason": "invalid observation index", "cycle": len(samples)}], bad_cycles, False
        if cycle != len(samples) or cycle >= len(plan["cycles"]):
            return samples, [{"reason": "unexpected observation index", "cycle": len(samples)}], bad_cycles, False
        vector = plan["cycles"][cycle]
        row = {"cycle": cycle, "reset": vector["reset"],
               "push": vector["accepted_push"], "pop": vector["accepted_pop"]}
        for name, bits in zip(OBSERVED, match.groups()[1:]):
            value = int(bits, 2) if set(bits) <= {"0", "1"} else None
            row[name] = value
            expected = vector["expected"][name]
            if expected is not None and value != expected:
                bad_cycles.add(cycle)
                if len(failures) < 8:
                    failures.append({"cycle": cycle, "signal": name, "expected": expected, "actual": value,
                                     "inputs": {k: vector[k] for k in ("reset", "push", "pop", "data_in")}})
        samples.append(row)
    complete = len(samples) == len(plan["cycles"])
    if not complete:
        failures.append({"reason": "incomplete observation stream", "cycle": len(samples)})
    return samples, failures, bad_cycles, complete


def _simulation_checks(root, plan, spec, report):
    samples, failures, bad_cycles, complete = observe(root / "simulation.log", plan)
    cleared = {"empty": 1, "full": 0, **dict.fromkeys(spec["taps"], 0)}
    findings = [sampled.reset(samples, cleared=cleared)]
    if "occupancy" in spec["taps"]:
        findings.append(sampled.fifo(samples, depth=spec["depth"],
                                     pointers=all(role in spec["taps"] for role in TAPS)))
    report["simulation"].update(
        status="passed" if complete and not failures and admission(findings) != "REJECT" else "failed",
        cycles=len(samples), failures=failures, findings=[finding.to_dict() for finding in findings],
    )
    obligations = plan["coverage_obligations"]
    covered = [name for name, cycles in obligations.items()
               if all(cycle < len(samples) and cycle not in bad_cycles for cycle in cycles)] if complete else []
    report["coverage"] = {
        "status": "passed" if len(covered) == len(obligations) else "failed",
        "covered": covered, "missing": sorted(obligations.keys() - set(covered)),
    }
    observations = root / "observations.json"
    write_json(observations, samples)
    report["observations_sha256"] = sha256(observations.read_bytes())


def _check_candidate(root, spec, rtl, tool, strategy, report):
    require_rtl(rtl)
    check_disk(root)
    plan = build_plan(spec, strategy)
    (root / "dut.sv").write_bytes(rtl.encode())
    write_json(root / "contract.json", spec)
    plan["rtl_sha256"] = report["rtl_sha256"]
    write_json(root / "plan.json", plan)
    report["plan_sha256"] = sha256((root / "plan.json").read_bytes())
    elaboration = elaborate(root, spec)
    report["elaboration"] = {"status": "failed" if elaboration["errors"] else "passed", **elaboration}
    if elaboration["errors"]:
        return
    bench = render_bench(spec, plan).encode()
    (root / "tb.sv").write_bytes(bench)
    report["bench_sha256"] = sha256(bench)
    compile_result, run_result = run_bench(root, tool)
    report["compile"] = compile_result
    if run_result is not None:
        report["simulation"] = {**run_result, "execution_status": run_result["status"], "cycles": 0}
        if run_result["status"] == "passed":
            _simulation_checks(root, plan, spec, report)


def check_candidate(spec, rtl, root, *, tool="iverilog", strategy="compact"):
    """Check a candidate and write evidence to a new output directory."""
    root = Path(root).resolve()
    root.mkdir()
    report = {
        "version": 1, "tool": tool, "strategy": strategy,
        "contract_sha256": sha256(json_bytes(spec)),
        "rtl_sha256": sha256(rtl.encode()) if isinstance(rtl, str) else None,
        **{phase: {"status": "unrun"} for phase in ("elaboration", "compile", "simulation", "coverage")},
    }
    try:
        _check_candidate(root, spec, rtl, tool, strategy, report)
    except UnsupportedFIFO as error:
        report["elaboration"] = {"status": "unsupported", "reason": str(error)}
    except ModuleNotFoundError as error:
        if error.name != "pyslang":
            raise
        report["elaboration"] = {"status": "unavailable", "reason": "pyslang unavailable"}
    except (OSError, DiskGuardError) as error:
        report["error"] = type(error).__name__
    except ValueError:
        report["elaboration"] = {"status": "failed", "reason": "elaboration setup failed"}
    report["passed"] = "error" not in report and all(
        report[phase]["status"] == "passed" for phase in ("elaboration", "compile", "simulation", "coverage")
    )
    write_json(root / "report.json", report)
    return report
