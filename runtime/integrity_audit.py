"""Audit existing independent trial receipts without replaying any model sessions.

The output contains aggregate counts only. Raw commands, paths, excerpts,
source hashes per run and model transcripts stay in the private evaluator.
"""
import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from runtime.campaign_evaluator import benchmark, verify_cached
from runtime.telemetry import Budget, Telemetry

INPUT_PATH = re.compile(r"bundle/input/[A-Za-z0-9_./-]+")
RUNTIME_PATH = re.compile(r"bundle/runtime/[A-Za-z0-9_./-]+")
READ_COMMAND = re.compile(r"\b(?:cat|head|tail|sed|rg|grep|nl|awk|read_text|read_bytes)\b")


def command_metrics(events):
    """Measure logged commands and literal read references, without token attribution."""
    counts = Counter()
    paths = Counter()
    commands = Counter()
    for event in events:
        item = event.get("item", {})
        if event.get("type") != "item.completed" or item.get("type") != "command_execution":
            continue
        command = item.get("command", "")
        output = item.get("aggregated_output", "") or ""
        counts["completed_commands"] += 1
        counts["nonzero_commands"] += item.get("exit_code") not in (0, None)
        counts["output_characters"] += len(output)
        counts["replay_client_syntax_errors"] += (
            "reproduce.py" in command and "SyntaxError: unterminated string literal" in output)
        counts["evidence_capture_commands"] += "optimization_readiness.py" in command and "capture" in command
        counts["successful_evidence_capture_commands"] += (
            "optimization_readiness.py" in command and "capture" in command and item.get("exit_code") == 0)
        counts["stage_runtime_references"] += "stage_runtime.py" in command
        counts["candidate_diff_references"] += "candidate.diff" in command
        counts["runtime_reference_commands"] += bool(RUNTIME_PATH.search(command))
        counts["skill_reference_commands"] += "SKILL.md" in command and bool(RUNTIME_PATH.search(command))
        commands[command] += 1
        if READ_COMMAND.search(command):
            referenced = set(INPUT_PATH.findall(command))
            paths.update(referenced)
            counts["input_read_reference_commands"] += bool(referenced)
            counts["log_read_reference_commands"] += "failure.log" in command or "simulation-" in command
            counts["rtl_read_reference_commands"] += any("/rtl/" in p or p.endswith((".v", ".sv")) for p in referenced)
    counts["repeat_literal_input_references"] = sum(max(n - 1, 0) for n in paths.values())
    counts["repeat_identical_commands"] = sum(max(n - 1, 0) for n in commands.values())
    return counts


def citation_issue_counts(diagnosis, packet):
    """Classify exact-match failures without altering any existing judgment."""
    counts = Counter()
    for entry in diagnosis["diagnosis_details"]["supporting_evidence"]:
        path = packet / entry["path"]
        if not path.is_file() or not path.resolve().is_relative_to(packet.resolve()):
            counts["unavailable"] += 1
            continue
        lines = path.read_text(errors="replace").splitlines()
        start, end = entry["start_line"], entry["end_line"]
        excerpt = entry["excerpt"]
        if not 1 <= start <= end <= len(lines):
            counts["invalid_range"] += 1
            continue
        span = "\n".join(lines[start - 1:end])
        if excerpt in span:
            counts["exact"] += 1
        elif " ".join(excerpt.split()) in " ".join(span.split()):
            counts["whitespace_normalized_only"] += 1
        elif excerpt in "\n".join(lines):
            counts["exact_elsewhere"] += 1
        else:
            counts["other_mismatch"] += 1
    return counts


def audit(normalized, roots_parent, product_hashes):
    groups = defaultdict(Counter)
    validation_cache = {}
    sessions = set()
    receipt_hashes = set()
    for row in normalized["rows"]:
        task, arm = row["challenge_id"], row["arm"]
        pair = Path(roots_parent) / row["cohort"] / f"{task}-r{row['repeat']}"
        private = pair / f"private-{arm.lower()}"
        manifest = benchmark.read(private / "experiment.json")
        if manifest["session_id"] in sessions or manifest["session_id"] != row["session_id"]:
            raise ValueError("session identity mismatch")
        sessions.add(manifest["session_id"])
        if manifest["status"] != row["independent_execution"] or manifest["budget"] != row["budget"]:
            raise ValueError("run status or budget differs from normalized receipt")
        if any(manifest[key] != row[key] for key in ("model_identifier", "reasoning_effort", "packet_sha256")):
            raise ValueError("run model or packet identity differs from normalized receipt")
        for name in ("isolation.json", "launch.json", "stderr.log"):
            if benchmark.sha(private / name) != manifest[name + "_sha256"]:
                raise ValueError("launch or isolation evidence changed")
        if (benchmark.read(private / "isolation.json") != manifest["isolation"] or
                manifest["isolation"]["status"] != row["isolation_status"]):
            raise ValueError("isolation receipt differs from manifest")
        seal = benchmark.read(pair / "trial/evaluator/seal.json")
        if seal["config_sha256"] != row["regression_plan_sha256"]:
            raise ValueError("regression configuration seal mismatch")
        benchmark.check_tree(pair / "trial/packet", seal["files"])
        event_file = private / "events.jsonl"
        if benchmark.sha(event_file) != manifest["events.jsonl_sha256"]:
            raise ValueError("event log hash mismatch")
        events = [json.loads(line) for line in event_file.read_text().splitlines() if line.strip()]
        telemetry = Telemetry(Budget(**manifest["budget"]))
        for event in events:
            telemetry.consume(event)
        measured = telemetry.record(manifest["wall_clock_seconds"])
        for key in ("session_id", "input_tokens", "output_tokens", "cached_input_tokens", "tool_calls"):
            if measured[key] != manifest[key]:
                raise ValueError("event telemetry differs from manifest")
        benchmark.check_tree(private / "returned", manifest["returned_hashes"])
        local = command_metrics(events)
        local["replay_client_syntax_error_sessions"] = int(local["replay_client_syntax_errors"] > 0)
        local.update(launches=1, qualified=int(row["independent_execution"] == "PASS"),
                     qualified_repairs=int(row["independent_execution"] == "PASS" and row["verified_repair"] == "PASS"),
                     input_tokens=manifest["input_tokens"], output_tokens=manifest["output_tokens"],
                     cached_input_tokens=manifest["cached_input_tokens"], tool_calls=manifest["tool_calls"],
                     simulation_count=manifest["simulation_count"], prompt_bytes=(private / "prompt.txt").stat().st_size)
        local["uncached_input_tokens"] = local["input_tokens"] - local["cached_input_tokens"]
        for replay in manifest["stages"]:
            replay_root = private / f"replay-{replay['request']}"
            if replay["status"] != "PASS":
                raise ValueError("expected original-failure reproduction did not pass")
            for stage in replay["stages"]:
                if benchmark.sha(replay_root / (stage["name"] + ".log")) != stage["log_sha256"]:
                    raise ValueError("original replay log changed")
            for name, digest in manifest["bundle_hashes"].items():
                if name.startswith("input/source/") and benchmark.sha(replay_root / name.removeprefix("input/")) != digest:
                    raise ValueError("original replay inputs changed")
            local["reproduction_receipts_verified"] += 1
        bundle = pair / f"arm-{arm.lower()}" / "bundle"
        for name, digest in manifest["bundle_hashes"].items():
            path = bundle / name
            if benchmark.sha(path) != digest:
                raise ValueError("bundle source differs from manifest")
            if name.startswith("runtime/"):
                local["runtime_bundle_bytes"] += path.stat().st_size
                local["runtime_bundle_files"] += 1
        if manifest.get("budget_violation") == "TOKEN_BUDGET":
            local["token_budget_exceeded"] += 1
        if manifest.get("reason") == "excerpt does not match the cited evidence":
            local["citation_failure"] += 1
            for kind, count in citation_issue_counts(benchmark.read(private / "returned/diagnosis.json"),
                                                      pair / "trial/packet").items():
                local["citation_" + kind] += count
        if row["candidate_patch"] == "ABSENT":
            local["qualified_missing_patch"] += 1
        evaluation_file = private / "evaluation.json"
        evaluation = benchmark.read(evaluation_file)
        if evaluation["status"] != row["regression_outcome"]:
            raise ValueError("regression outcome mismatch")
        if "diagnosis_sha256" in evaluation:
            frozen = benchmark.frozen_response(pair / "trial", arm)
            if (benchmark.sha(frozen / "diagnosis.json") != evaluation["diagnosis_sha256"] or
                    evaluation["diagnosis_sha256"] != manifest["returned_hashes"]["diagnosis.json"]):
                raise ValueError("frozen diagnosis binding mismatch")
        if evaluation["status"] == "PASS":
            info = evaluation["screen"]
            review = benchmark.read(private / "repair-review.json")
            if (benchmark.sha(evaluation_file) != review["evaluation_sha256"] or
                    benchmark.sha(private / "returned/candidate.diff") != info["candidate_diff_sha256"] or
                    review["candidate_diff_sha256"] != info["candidate_diff_sha256"] or
                    review["candidate_source_sha256"] != info["candidate_source_sha256"] or
                    review["validation_sha256"] != evaluation["validation_sha256"] or
                    review["config_sha256"] != row["regression_plan_sha256"] or review["decision"] != row["verified_repair"]):
                raise ValueError("repair review binding mismatch")
            validation = Path(evaluation["validation_path"])
            if benchmark.sha(validation) != evaluation["validation_sha256"]:
                raise ValueError("validation receipt hash mismatch")
            if validation not in validation_cache:
                validation_cache[validation] = verify_cached(validation, info["candidate_source_hashes"])
            report = validation_cache[validation]
            if any(report["candidate_source_hashes"].get(name) != digest
                   for name, digest in info["candidate_source_hashes"].items()) or len(report["stages"]) != row["stage_count"]:
                raise ValueError("cached receipt source or stage count mismatch")
            receipt_hashes.add(evaluation["validation_sha256"])
            local["passing_validation"] += 1
            local["executed_validation" if evaluation["cache"] == "EXECUTED" else "reused_validation"] += 1
            local["represented_stages"] += row["stage_count"]
            if evaluation["cache"] == "EXECUTED":
                local["executed_stages"] += row["stage_count"]
            product = product_hashes.get(task, {})
            if product and all(info["candidate_source_hashes"].get(name) == digest for name, digest in product.items()):
                local["product_rtl_matches"] += 1
                local["qualified_product_rtl_matches"] += row["independent_execution"] == "PASS"
        for group in ("all", arm, task, f"budget-{row['budget']['tokens']}",
                      f"budget-{row['budget']['tokens']}/{arm}", f"{task}/{arm}", row["cohort"]):
            groups[group].update(local)
    return {"groups": {name: dict(counts) for name, counts in sorted(groups.items())},
            "distinct_sessions": len(sessions), "verified_unique_validation_receipts": len(receipt_hashes)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("normalized", type=Path)
    parser.add_argument("--roots-parent", type=Path, required=True)
    parser.add_argument("--product-hashes", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(benchmark.read(args.normalized), args.roots_parent,
                           benchmark.read(args.product_hashes)), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
