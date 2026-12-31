"""Offline audit of independent, local HWE-bench evaluator runs; no agent access."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from tools.v16 import bench


def classify(log: str, simulation: bool) -> str:
    if simulation:
        return "check_verdict_or_exit"
    patterns = (
        ("missing_riscv", r"riscv\S*-(?:gcc|as): (?:not found|[Nn]o such file|[Cc]ommand not found)|RISC-V toolchain|riscv\S*-gcc.*(?:Error 127|does not exist)"),
        ("missing_fusesoc", r"fusesoc[^\n]{0,100}(?:not found|No such file)"),
        ("missing_iverilog", r"(?:iverilog|vvp)[: ][^\n]{0,100}(?:not found|No such file)"),
        ("source_or_patch", r"patch failed|patch does not apply|error: .*No such file|corrupt patch"),
        ("missing_dependency", r"Cannot find file|No such file|command not found|not found"),
        ("tool_or_design_incompatibility", r"%Error|error:|Error [12]"),
    )
    for name, pattern in patterns:
        if re.search(pattern, log, flags=re.I):
            return name
    return "no_simulation_witness"


def audit_case(task, directory):
    raw = json.loads((directory / "result.json").read_bytes())
    if raw["id"] != bench.identity(task) or raw["base"] != bench.baseline(task):
        raise ValueError("wrong task or checkout")
    if raw["status"] == "BLOCKED_SOURCE":
        if "before" in raw or "after" in raw:
            raise ValueError("contradictory source receipt")
        return {"status": "BLOCKED_SOURCE", "reason": "missing_git_object"}
    proofs = {}
    extended_results = []
    causes = set()
    for tag in ("before", "after"):
        stage = raw[tag]
        output = (directory / f"{tag}.out").read_bytes()
        trace = (directory / f"{tag}.err").read_bytes()
        if (bench.digest(output), bench.digest(trace)) != (stage["stdout_sha256"], stage["trace_sha256"]):
            raise ValueError("modified raw log")
        text, events = output.decode(errors="replace"), trace.decode(errors="replace")
        grade = bench.grade(text, events, stage["rc"], task["f2p_tests"])
        if any(stage[key] != value for key, value in grade.items()):
            raise ValueError("stale verdict")
        ready = text.startswith("AICFLOW_TEST_STARTED\n")
        compiler = bool(re.search(r'execve\("(?:[^"]*/)?(?:verilator_bin|iverilog)", .*?\)\s+= 0$', events, re.M))
        # Keep the original strict parser as the primary outcome. Check if a
        # multi-word test name or custom Verilator -o target was unrecognized.
        extra = bench.grade(text, events, stage["rc"], task["f2p_tests"], extended=True)
        extended_results.append(extra["status"] if ready and compiler else "UNVERIFIED")
        if not ready or not compiler or stage["status"] == "UNVERIFIED":
            logged = "\n".join(line for line in events.splitlines() if "execve(" not in line)
            if extra["status"] != "UNVERIFIED" and ready and compiler:
                causes.add("nonstandard_name")
            elif stage["rc"] == 124:
                causes.add("timeout")
            else:
                causes.add(classify(text + "\n" + logged, stage["executed"]))
        linked = bench.linked_execution(events)
        if raw["status"] == "REPRODUCED" and not linked:
            raise ValueError("missing independent linking witness")
        proofs[tag] = {**grade, "linked_execution": linked, "compiler": compiler, "setup": ready,
                       "stdout_sha256": stage["stdout_sha256"], "trace_sha256": stage["trace_sha256"]}
    statuses = proofs["before"]["status"], proofs["after"]["status"]
    result = "BLOCKED_ENV" if causes else ("REPRODUCED" if statuses == ("FAIL", "PASS") else "MISMATCH")
    if result != raw["status"]:
        raise ValueError("unverified reproduction")
    return {"status": result, "reason": ",".join(sorted(causes)),
            "extra_parser_f2p": result != "REPRODUCED" and extended_results == ["FAIL", "PASS"],
            **proofs}


def report(dataset, folders):
    tasks = bench.load(dataset)
    plan = bench.plan(tasks)
    selected = set()
    dirs = {}
    delayed = set()
    for folder in folders:
        if json.loads((folder / "plan.json").read_bytes()) != plan:
            raise ValueError("runs do not share the same plan")
        for item in json.loads((folder / "results.json").read_bytes()):
            if item["id"] in selected:
                prev = dirs[item["id"]]
                missing = json.loads((prev/"result.json").read_bytes())
                if missing != {"id": item["id"], "base": item["base"], "status": "BLOCKED_SOURCE"} or any(
                        prev.glob("*.out")) or any(prev.glob("*.err")) or item["id"] in delayed:
                    raise ValueError("overlapping runs")
                delayed.add(item["id"])
            selected.add(item["id"])
            name = item["id"].split("/")[1].replace("#", "-")
            if not re.fullmatch("[A-Za-z0-9-]+", name):
                raise ValueError("invalid case path")
            dirs[item["id"]] = folder / name
            if item != json.loads((dirs[item["id"]] / "result.json").read_bytes()):
                raise ValueError("edited batch")
    planned = {bench.identity(t) for t in tasks if t["repo"] in bench.SUPPORTED}
    if selected != planned:
        raise ValueError("incomplete or unexpected benchmark coverage")
    by_repo = {}
    cases = []
    for task, item in zip(tasks, plan["cases"], strict=True):
        name = item["id"]
        if name in dirs:
            item.update(audit_case(task, dirs[name]))
            if name in delayed:
                item["initial_status"] = "BLOCKED_SOURCE"
        else:
            item.update(status="UNSUPPORTED", reason=item["backend"])
        by_repo.setdefault(item["id"].split("#")[0], Counter())[item["status"]] += 1
        cases.append(item)
    return {"revision": bench.REVISION, "sha256": bench.SHA, "by_repository": by_repo,
            "counts": Counter(i["status"] for i in cases), "cases": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("runs", type=Path, nargs="+")
    args = parser.parse_args()
    print(json.dumps(report(args.dataset, args.runs), indent=2, sort_keys=True))
