"""Screen and evaluate frozen candidates in the trusted evaluator.

Identical candidate source trees may reuse a passing validation result only
under the same sealed input, regression plan and tool environment.
"""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/rtl-ppa-optimization/scripts"
sys.path.insert(0, str(SCRIPTS))
import independent_blind_debug as benchmark

UNSAFE_ADDITION = re.compile(r"\$(?:system|fopen|fwrite|readmem|finish|stop|exit)\b|"
                             r'\b(?:force|release|DPI-C)\b|\x60(?:include|define|undef)\b', re.I)


def screen(config, trial, arm):
    root = Path(trial)
    cfg = benchmark.read(config)
    packet = root / "packet"
    seal = benchmark.read(root / "evaluator/seal.json")
    if benchmark.sha(config) != seal["config_sha256"]:
        raise ValueError("config seal mismatch")
    benchmark.check_tree(packet, seal["files"])
    frozen = benchmark.frozen_response(root, arm)
    patch = frozen / "candidate.diff"
    if not patch.is_file():
        raise ValueError("no candidate patch")
    for line in patch.read_text().splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            if UNSAFE_ADDITION.search(line[1:]):
                raise ValueError("candidate introduces simulation control or external access")
    with tempfile.TemporaryDirectory(prefix="aicflow-screen-") as temp:
        target = Path(temp) / "source"
        benchmark.copy_snapshot(packet / "source", target, cfg["files"])
        subprocess.run(["git", "apply", "--check", "--", str(patch.resolve())],
                       cwd=target, check=True, capture_output=True)
        subprocess.run(["git", "apply", "--", str(patch.resolve())],
                       cwd=target, check=True, capture_output=True)
        differences = benchmark.integrity(packet / "source", target, cfg["patchable_rtl"])
        hashes = benchmark.inventory(target)
    payload = {"packet": benchmark.sha(packet / "challenge.json"),
               "config": benchmark.sha(config), "candidate_source": hashes}
    return {"candidate_source_sha256": hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode()).hexdigest(),
        "candidate_source_hashes": hashes, "changed_rtl": differences,
        "candidate_diff_sha256": benchmark.sha(patch)}


def verify_cached(validation_path, expected_sources):
    path = Path(validation_path)
    report = benchmark.read(path)
    if report.get("status") != "PASS":
        raise ValueError("only passing validation can be reused")
    for name, digest in expected_sources.items():
        if report["candidate_source_hashes"].get(name) != digest:
            raise ValueError("cached candidate source mismatch")
    for name, digest in report["candidate_source_hashes"].items():
        if benchmark.sha(path.parent / "candidate" / name) != digest:
            raise ValueError("cached source changed")
    for stage in report["stages"]:
        if stage["status"] != "PASS" or benchmark.sha(
                path.parent / (stage["name"] + ".log")) != stage["log_sha256"]:
            raise ValueError("cached validation evidence changed")
    return report


def evaluate_pair_arm(pair, arm, config, key, cache_root, *, include_budget_exceeded=False):
    """Evaluate an independent returned response; budget-exceeded repairs stay exploratory."""
    from runtime.diagnosis import validate_details
    import fcntl

    pair = Path(pair)
    trial = pair / "trial"
    private = pair / f"private-{arm.lower()}"
    record = benchmark.read(private / "experiment.json")
    qualified = record["status"] == "PASS"
    result = {"qualified": qualified, "status": "NOT_RUN"}
    if not qualified:
        returned = private / "returned"
        if (not include_budget_exceeded or record.get("budget_violation") != "TOKEN_BUDGET"
                or record.get("isolation", {}).get("status") != "PASS"
                or record.get("artifact_integrity") != "PASS"
                or not any(replay["status"] == "PASS" for replay in record.get("stages", []))
                or not (returned / "diagnosis.json").is_file()):
            result["reason"] = "session does not meet exploratory freeze conditions"
            return result
        benchmark.check_tree(returned, record["returned_hashes"])
        diagnosis = benchmark.read(returned / "diagnosis.json")
        validate_details(diagnosis.get("diagnosis_details"), trial / "packet")
        if not (trial / "evaluator" / f"{arm}-freeze-receipt.json").exists():
            attestation = {"model": record["model_identifier"], "budget": record["budget"],
                           "reasoning_effort": record["reasoning_effort"],
                           "session_id": record["session_id"], "challenge_id": diagnosis["challenge_id"],
                           "arm": arm, "isolation_review": "PASS", "diagnosis_only": True,
                           "budget_violation": "TOKEN_BUDGET", "independent_execution": "BLOCKED",
                           "handoff_sha256": benchmark.sha(
                               trial / "evaluator" / f"{arm}-handoff.json")}
            path = private / "exploratory-attestation.json"
            benchmark.write(path, attestation)
            benchmark.freeze(config, trial, returned, arm, path)
    frozen = benchmark.frozen_response(trial, arm)
    cfg = benchmark.read(config)
    if benchmark.sha(key) != cfg["answer_key_sha256"]:
        raise ValueError("scoring key changed")
    score = benchmark.score_response(key, frozen / "diagnosis.json")
    result.update(score=score, diagnosis_sha256=benchmark.sha(frozen / "diagnosis.json"))
    score_path = trial / "evaluator" / f"{arm}-score.json"
    if not score_path.exists():
        benchmark.write(score_path, score)
    if not (frozen / "candidate.diff").is_file():
        result["reason"] = "no patch"
        return result
    info = screen(config, trial, arm)
    result["screen"] = info
    # One local evaluator cache per verified tool environment and campaign.
    cache_root = Path(cache_root)
    cache_root.mkdir(mode=0o700, exist_ok=True)
    stem = info["candidate_source_sha256"]
    with (cache_root / (stem + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        receipt = cache_root / (stem + ".json")
        if receipt.exists():
            cached = benchmark.read(receipt)
            path = Path(cached["path"])
            if benchmark.sha(path) != cached["sha256"]:
                raise ValueError("cached validation manifest changed")
            report = verify_cached(path, info["candidate_source_hashes"])
            if [stage["name"] for stage in report["stages"]] != [stage["name"] for stage in cfg["stages"]]:
                raise ValueError("cached regression stage plan incomplete")
            reused = "PASS_REUSE"
        else:
            report = benchmark.validate(config, trial, arm)
            path = trial / "evaluator" / f"{arm}-validation/validation.json"
            reused = "EXECUTED"
            if report["status"] == "PASS":
                benchmark.write(receipt, {"path": str(path), "sha256": benchmark.sha(path)})
        result.update(status=report["status"], validation_path=str(path),
                      validation_sha256=benchmark.sha(path), cache=reused,
                      stage_count=len(report["stages"]))
    return result


def record_repair_review(config, trial, arm, evaluation, reviewer, decision, rationale, destination):
    """Bind a challenge-scoped review to either executed or source-identical cached evidence."""
    if decision not in {"PASS", "FAIL"} or not reviewer.strip() or not rationale.strip():
        raise ValueError("explicit review decision and rationale required")
    result = benchmark.read(evaluation)
    if result.get("status") != "PASS":
        raise ValueError("review requires a completed passing regression")
    info = screen(config, trial, arm)
    if info != result["screen"]:
        raise ValueError("candidate screening receipt changed")
    report_path = Path(result["validation_path"])
    if benchmark.sha(report_path) != result["validation_sha256"]:
        raise ValueError("validation result changed")
    report = verify_cached(report_path, info["candidate_source_hashes"])
    expected = [stage["name"] for stage in benchmark.read(config)["stages"]]
    if [stage["name"] for stage in report["stages"]] != expected:
        raise ValueError("regression stage plan incomplete")
    receipt = {"arm": arm, "scope": "sealed_challenge_and_configured_regression",
               "decision": decision, "reviewer": reviewer, "rationale": rationale,
               "candidate_diff_sha256": info["candidate_diff_sha256"],
               "candidate_source_sha256": info["candidate_source_sha256"],
               "validation_sha256": benchmark.sha(report_path),
               "evaluation_sha256": benchmark.sha(evaluation),
               "validation_mode": result["cache"],
               "config_sha256": benchmark.sha(config)}
    benchmark.write(destination, receipt)
    return receipt
