"""Monitor completed pairs and run the trusted candidate evaluator."""
import argparse
import concurrent.futures
import os
import time
from pathlib import Path

from runtime.campaign_evaluator import benchmark, evaluate_pair_arm


def evaluate(root, key_dir, cache, concurrency, include_budget_exceeded, wait_seconds=86400):
    # Limit the cache to the current tool identity and license setup. The
    # fingerprint remains private; no license information is returned to agents.
    import hashlib
    import shutil
    import subprocess
    vcs = Path(shutil.which("vcs") or "/usr/local/bin/vcs")
    version = subprocess.check_output([str(vcs), "-ID"], stderr=subprocess.STDOUT,
                                      timeout=30)
    identity = hashlib.sha256(version + benchmark.sha(vcs).encode()).hexdigest()
    cache = Path(cache) / identity
    cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    for name in list(os.environ):
        if any(word in name for word in ("API_KEY", "TOKEN", "PASSWORD")) and "LICENSE" not in name:
            os.environ.pop(name, None)
    root = Path(root)
    tasks = {t["challenge_id"]: t for t in benchmark.read(root / "tasks.json")}
    plan = benchmark.read(root / "plan.json")
    seen = set()

    def worker(pair, arm, task):
        target = pair / f"private-{arm.lower()}/evaluation.json"
        try:
            result = evaluate_pair_arm(pair, arm,
                                       Path(task["config"]), Path(key_dir) / f"{task['challenge_id']}.json",
                                       cache, include_budget_exceeded=include_budget_exceeded)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            result = {"status": "FAIL", "reason": str(error)}
        benchmark.write(target, result)
        print(pair.name, arm, result["status"], result.get("cache", ""), flush=True)

    submitted = []
    deadline = time.monotonic() + wait_seconds
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        while len(seen) != len(plan["trials"]):
            if time.monotonic() >= deadline:
                raise TimeoutError("campaign manifests incomplete; resume after launcher completion")
            for row in plan["trials"]:
                task = tasks[row["challenge_id"]]
                pair = root / f"{row['challenge_id']}-r{row['repeat']}"
                arm = row["arm"]
                ident = (pair, arm)
                if ident in seen:
                    continue
                if not all((pair / f"private-{a}/experiment.json").is_file() for a in "ab"):
                    continue
                seen.add(ident)
                if not (pair / f"private-{arm.lower()}/evaluation.json").exists():
                    submitted.append(pool.submit(worker, pair, arm, task))
            if len(seen) != len(plan["trials"]):
                time.sleep(5)
        for future in concurrent.futures.as_completed(submitted):
            future.result()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--key-dir", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--include-budget-exceeded", action="store_true")
    parser.add_argument("--wait-seconds", type=int, default=86400)
    args = parser.parse_args()
    evaluate(args.root, args.key_dir, args.cache, args.concurrency, args.include_budget_exceeded,
             args.wait_seconds)


if __name__ == "__main__":
    main()
