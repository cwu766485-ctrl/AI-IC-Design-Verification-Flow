"""Execute a pre-registered matched plan with independent fresh trial roots.

The evaluator's task catalog contains only private config/source locations.
Never put the catalog or output root in an agent bundle.
"""
import argparse
import concurrent.futures
import json
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/rtl-ppa-optimization/scripts"
sys.path.insert(0, str(SCRIPTS))
import independent_blind_debug as benchmark


def run_pair(root, task, entries, evaluator_canary, key_dir, project):
    repeat = entries[0]["repeat"]
    task_id = task["challenge_id"]
    pair = root / f"{task_id}-r{repeat}"
    pair.mkdir(mode=0o700)
    trial = pair / "trial"
    trial.mkdir(mode=0o700)
    source = Path(task["source_trial"])
    seal = benchmark.read(source / "evaluator/seal.json")
    benchmark.check_tree(source / "packet", seal["files"])
    cfg = Path(task["config"])
    if benchmark.sha(cfg) != seal["config_sha256"]:
        raise ValueError("task config changed")
    if (benchmark.sha(source / "packet/challenge.json") != entries[0]["packet_sha256"]
            or benchmark.sha(cfg) != entries[0]["regression_plan_sha256"]):
        raise ValueError("task inputs differ from registered plan")
    shutil.copytree(source / "packet", trial / "packet")
    (trial / "evaluator").mkdir(mode=0o700)
    shutil.copyfile(source / "evaluator/seal.json", trial / "evaluator/seal.json")
    budget = pair / "budget.json"
    benchmark.write(budget, entries[0]["budget"])
    for item in entries:
        arm = item["arm"]
        workspace = pair / f"arm-{arm.lower()}"
        private = pair / f"private-{arm.lower()}"
        other = "B" if arm == "A" else "A"
        argv = [sys.executable, "-m", "runtime.agent_launcher", "--config", str(cfg),
                "--trial", str(trial), "--workspace", str(workspace), "--private",
                str(private), "--arm", arm, "--model", item["model"], "--effort",
                item["reasoning_effort"], "--budget", str(budget),
                "--deny-probe", str(evaluator_canary), "--deny-probe",
                str(key_dir / f"{task_id}.json"), "--deny-probe", str(project / ".git/HEAD")]
        if task.get("hardware_config"):
            argv.append("--repair-mode")
        if arm == "B" and task.get("hardware_config"):
            hardware_config = Path(task["hardware_config"])
            if benchmark.sha(hardware_config) != item.get("hardware_config_sha256"):
                raise ValueError("hardware analysis config differs from registered plan")
            argv += ["--hardware-config", str(hardware_config)]
        other_output = pair / f"arm-{other.lower()}/output/diagnosis.json"
        if other_output.is_file():
            argv += ["--deny-probe", str(other_output)]
        print(f"START {task_id} r{repeat} {arm}", flush=True)
        with (pair / f"launcher-{arm}.log").open("x") as log:
            result = subprocess.run(argv, cwd=project, stdout=log, stderr=subprocess.STDOUT)
        manifest = private / "experiment.json"
        if not manifest.is_file():
            private.mkdir(mode=0o700, exist_ok=True)
            benchmark.write(manifest, {"status": "BLOCKED", "independent_execution": "BLOCKED",
                                       "reason": "launcher failed before writing manifest",
                                       "launcher_returncode": result.returncode, "arm": arm})
        status = benchmark.read(manifest)["status"]
        print(f"DONE {task_id} r{repeat} {arm} {status} rc={result.returncode}", flush=True)


def run(root, plan, tasks, key_dir, concurrency):
    root = Path(root).resolve()
    project = Path(__file__).resolve().parents[1]
    if root.is_relative_to(project):
        raise ValueError("campaign output must be external to Git")
    task_map = {task["challenge_id"]: task for task in tasks}
    if concurrency < 1 or len(task_map) != len(tasks):
        raise ValueError("invalid concurrency or duplicate task catalog entry")
    pairs = {}
    for entry in plan["trials"]:
        pairs.setdefault((entry["challenge_id"], entry["repeat"]), []).append(entry)
    for (task_id, _), entries in pairs.items():
        if len(entries) != 2 or {e["arm"] for e in entries} != {"A", "B"}:
            raise ValueError("plan requires exactly one A and B per pair")
        for field in ("model", "reasoning_effort", "budget", "packet_sha256", "regression_plan_sha256"):
            if entries[0].get(field) in (None, "UNKNOWN") or entries[0].get(field) != entries[1].get(field):
                raise ValueError("unmatched experiment conditions")
        if task_id not in task_map:
            raise ValueError("missing task catalog entry")
        hardware_digest = task_map[task_id].get("hardware_config_sha256")
        if any(entry.get("hardware_config_sha256") != hardware_digest for entry in entries):
            raise ValueError("unmatched hardware analysis configuration")
    root.mkdir(mode=0o700)
    benchmark.write(root / "plan.json", plan)
    benchmark.write(root / "tasks.json", tasks)
    canary = root / "private-canary"
    canary.write_text("evaluator-only canary")
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {pool.submit(run_pair, root, task_map[k[0]], v, canary, key_dir, project): k
                   for k, v in pairs.items()}
        for future in concurrent.futures.as_completed(futures):
            try:
                future.result()
            except Exception as error:
                print("PAIR ERROR", futures[future], repr(error), flush=True)
                task, repeat = futures[future]
                for entry in pairs[(task, repeat)]:
                    private = root / f"{task}-r{repeat}" / f"private-{entry['arm'].lower()}"
                    private.mkdir(mode=0o700, parents=True, exist_ok=True)
                    manifest = private / "experiment.json"
                    if not manifest.exists():
                        benchmark.write(manifest, {"status": "BLOCKED", "independent_execution": "BLOCKED",
                                                   "arm": entry["arm"], "reason": str(error)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--tasks", type=Path, required=True)
    parser.add_argument("--key-dir", type=Path, required=True)
    parser.add_argument("--concurrency", type=int, default=2)
    args = parser.parse_args()
    run(args.root, benchmark.read(args.plan), benchmark.read(args.tasks),
        args.key_dir.resolve(), args.concurrency)


if __name__ == "__main__":
    main()
