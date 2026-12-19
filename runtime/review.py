"""Trusted evaluator receipt for challenge-scoped semantic review."""
import argparse
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/rtl-ppa-optimization/scripts"
sys.path.insert(0, str(SCRIPTS))
import independent_blind_debug as benchmark


def record_review(config_path, trial, arm, decision, reviewer, rationale):
    """Bind an actual reviewer decision to frozen candidate and all validation evidence."""
    if decision not in ("PASS", "FAIL") or not reviewer.strip() or not rationale.strip():
        raise ValueError("explicit review decision, reviewer and rationale required")
    root = Path(trial)
    cfg = benchmark.read(config_path)
    seal = benchmark.read(root / "evaluator/seal.json")
    if benchmark.sha(config_path) != seal["config_sha256"]:
        raise ValueError("validation configuration changed")
    benchmark.check_tree(root / "packet", seal["files"])
    frozen = benchmark.frozen_response(root, arm)
    output = root / "evaluator" / f"{arm}-validation"
    record = benchmark.read(output / "validation.json")
    expected = [stage["name"] for stage in cfg["stages"]]
    results = record["stages"]
    if decision == "PASS" and (record["status"] != "PASS" or
                               [stage["name"] for stage in results] != expected or
                               any(stage["status"] != "PASS" for stage in results)):
        raise ValueError("semantic PASS requires complete passing configured regression")
    for stage in results:
        if benchmark.sha(output / f"{stage['name']}.log") != stage["log_sha256"]:
            raise ValueError("validation log hash changed")
    for name, digest in record["candidate_source_hashes"].items():
        if benchmark.sha(output / "candidate" / name) != digest:
            raise ValueError("candidate source hash changed")
    receipt = {"arm": arm, "challenge_id": cfg["challenge_id"],
               "scope": "sealed_challenge_and_configured_regression",
               "semantic_integrity_review": decision, "patch_correctness": decision,
               "reviewer": reviewer, "rationale": rationale,
               "candidate_diff_sha256": benchmark.sha(frozen / "candidate.diff"),
               "validation_sha256": benchmark.sha(output / "validation.json"),
               "config_sha256": benchmark.sha(config_path)}
    benchmark.write(output / "semantic-review.json", receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--trial", required=True)
    parser.add_argument("--arm", choices=("A", "B"), required=True)
    parser.add_argument("--decision", choices=("PASS", "FAIL"), required=True)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--rationale", required=True)
    args = parser.parse_args()
    result = record_review(args.config, args.trial, args.arm, args.decision,
                           args.reviewer, args.rationale)
    print(result["semantic_integrity_review"], result["scope"])


if __name__ == "__main__":
    main()
