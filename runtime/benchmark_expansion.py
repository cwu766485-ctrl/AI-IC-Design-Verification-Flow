"""Qualify and seal held-out historical tasks in the independent evaluator.

Plans supply isolated before/after sources, reviewed specifications, fixed
reference and original historical provenance. Only neutral packets leave
the evaluator; localization/repair keys remain in its private catalog.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

from runtime.campaign_evaluator import benchmark


def verify_history(entry, changed_rtl):
    """Bind each changed file to a real historical corrective commit."""
    repo = Path(entry["historical_repo"]).resolve()
    command = ["git", "-C", str(repo)]
    commit = subprocess.check_output([*command, "rev-parse", "--verify", entry["historical_commit"] + "^{commit}"]).decode().strip()
    parent = subprocess.check_output([*command, "rev-parse", commit + "^"]).decode().strip()
    changed = set(subprocess.check_output([*command, "diff", "--name-only", parent, commit]).decode().splitlines())
    if not set(changed_rtl) <= changed:
        raise ValueError("qualified RTL change not present in historical commit")
    diff = subprocess.check_output([*command, "diff", parent, commit, "--", *changed_rtl])
    return {"commit": commit, "parent": parent, "historical_diff_sha256": hashlib.sha256(diff).hexdigest()}


def qualify(entry, output):
    identifier = entry["challenge_id"]
    task = output / identifier
    task.mkdir(mode=0o700)
    cfg = benchmark.read(entry["config"])
    if cfg["challenge_id"] != identifier or cfg.get("leakage_review") != "PASS":
        raise ValueError("unreviewed benchmark entry")
    if entry["origin"] != "historical" or not entry["historical_commit"] or not entry["defect_family"]:
        raise ValueError("historical provenance required")
    before, after = Path(cfg["source"]), Path(entry["fixed_source"])
    files = cfg["files"]
    # Source revisions must retain identical public verification inputs.
    changes = [name for name in files if benchmark.sha(before / name) != benchmark.sha(after / name)]
    if not changes or not set(changes) <= set(cfg["patchable_rtl"]):
        raise ValueError("fixed reference differs outside permitted RTL")
    history = verify_history(entry, changes)
    key = Path(entry["answer_key"])
    if benchmark.sha(key) != cfg["answer_key_sha256"]:
        raise ValueError("private answer key digest mismatch")
    trial = task / "trial"
    result = benchmark.prepare(entry["config"], trial)
    if result["status"] != "PASS":
        raise ValueError("historical reproduction did not qualify")
    reference = task / "reference"
    benchmark.copy_snapshot(after, reference, files)
    for fixture in cfg.get("private_fixtures", []):
        source = Path(fixture["source"])
        path = reference / fixture["path"]
        if not path.resolve().is_relative_to(reference.resolve()) or path.exists() or benchmark.sha(source) != fixture["sha256"]:
            raise ValueError("invalid private regression fixture")
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, path)
    hashes = benchmark.inventory(reference)
    stages = []
    for stage in cfg["stages"]:
        record = benchmark.execute(reference, stage, task / (stage["name"] + ".log"))
        stages.append(record)
        if any(benchmark.sha(reference / name) != digest for name, digest in hashes.items()):
            raise ValueError("fixed control changed frozen source")
        if record["status"] != "PASS":
            break
    passed = len(stages) == len(cfg["stages"]) and all(stage["status"] == "PASS" for stage in stages)
    receipt = {"status": "PASS" if passed else "FAIL", "challenge_id": identifier,
               "historical_commit": entry["historical_commit"], "defect_family": entry["defect_family"],
               "changed_rtl": changes, "historical_provenance": history, "fixed_source_sha256": hashes, "stages": stages,
               "packet_sha256": benchmark.sha(trial / "packet/challenge.json"),
               "regression_plan_sha256": benchmark.sha(entry["config"])}
    benchmark.write(task / "qualification.json", receipt)
    if not passed:
        raise ValueError(f"fixed reference regression failed: {identifier}")
    return verify_qualification(entry, output)


def verify_qualification(entry, output):
    identifier = entry["challenge_id"]
    task = Path(output) / identifier
    trial = task / "trial"
    path = task / "qualification.json"
    receipt = benchmark.read(path)
    cfg = benchmark.read(entry["config"])
    seal = benchmark.read(trial / "evaluator/seal.json")
    benchmark.check_tree(trial / "packet", seal["files"])
    if (receipt["status"] != "PASS" or receipt["challenge_id"] != identifier
            or receipt["historical_commit"] != entry["historical_commit"]
            or receipt["defect_family"] != entry["defect_family"]
            or receipt["packet_sha256"] != benchmark.sha(trial / "packet/challenge.json")
            or receipt["regression_plan_sha256"] != benchmark.sha(entry["config"])
            or seal["config_sha256"] != receipt["regression_plan_sha256"]
            or [stage["name"] for stage in receipt["stages"]] != [stage["name"] for stage in cfg["stages"]]):
        raise ValueError("qualification receipt identity mismatch")
    history = verify_history(entry, receipt["changed_rtl"])
    if receipt.get("historical_provenance", history) != history:
        raise ValueError("historical provenance changed")
    for name, digest in receipt["fixed_source_sha256"].items():
        if benchmark.sha(task / "reference" / name) != digest:
            raise ValueError("fixed qualification source changed")
    for stage in receipt["stages"]:
        if stage["status"] != "PASS" or benchmark.sha(task / (stage["name"] + ".log")) != stage["log_sha256"]:
            raise ValueError("qualification stage receipt changed")
    return {"challenge_id": identifier, "origin": "historical", "split": "heldout",
            "project": entry["project"], "defect_family": entry["defect_family"],
            "source_trial": str(trial), "config": entry["config"],
            "packet_sha256": receipt["packet_sha256"], "regression_plan_sha256": receipt["regression_plan_sha256"],
            "qualification_sha256": benchmark.sha(path)}


def expand(development, entries, output, jobs, qualified_roots=()):
    ids = [row["challenge_id"] for row in [*development, *entries]]
    if len(set(ids)) != len(ids) or len(development) != 6 or len(entries) != 9:
        raise ValueError("expected six distinct development and nine distinct held-out tasks")
    from collections import Counter
    if Counter(row["project"] for row in entries) != {"NMAForge": 3, "DSM TX": 3, "NutShell": 3}:
        raise ValueError("held-out project allocation mismatch")
    dev_families = {row.get("defect_family") for row in development}
    if any(row["defect_family"] in dev_families for row in entries):
        raise ValueError("defect family crosses development/held-out split")
    output.mkdir(mode=0o700)
    accepted, pending, failures = {}, [], {}
    for row in entries:
        for root in qualified_roots:
            try:
                accepted[row["challenge_id"]] = verify_qualification(row, root)
                break
            except (ValueError, OSError, KeyError):
                continue
        else:
            pending.append(row)
    with ThreadPoolExecutor(max_workers=jobs) as executor:
        futures = {executor.submit(qualify, row, output): row["challenge_id"] for row in pending}
        for future in as_completed(futures):
            identifier = futures[future]
            try:
                accepted[identifier] = future.result()
            except (ValueError, OSError, KeyError) as exc:
                failures[identifier] = str(exc)
    if failures:
        benchmark.write(output / "partial.json", {"accepted": list(accepted.values()), "failures": failures})
        raise ValueError(f"{len(failures)} held-out task qualifications failed")
    heldout = [accepted[row["challenge_id"]] for row in entries]
    catalog = [{**row, "split": "development"} for row in development] + heldout
    benchmark.write(output / "catalog.json", catalog)
    benchmark.write(output / "summary.json", {"development": len(development), "heldout": len(heldout),
                                               "projects": dict(Counter(row["project"] for row in heldout)),
                                               "fixed_reference_pass": len(heldout)})
    return catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development", type=Path, required=True)
    parser.add_argument("--entries", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--qualified-root", type=Path, action="append", default=[])
    args = parser.parse_args()
    expand(json.loads(args.development.read_text()), json.loads(args.entries.read_text()), args.output, args.jobs, args.qualified_root)


if __name__ == "__main__":
    main()
