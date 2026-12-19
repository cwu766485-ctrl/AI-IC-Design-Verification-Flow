"""Trusted evaluation and all-attempt cost accounting for the four-arm study."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from runtime.campaign_evaluator import benchmark, evaluate_pair_arm
from runtime.diagnosis import validate_details
from runtime.phase9 import usage

UNKNOWN = "UNKNOWN"


def evaluate(root, key_dir, *, jobs=2):
    root = Path(root)
    # Match V1 evaluator sanitation while retaining licensed EDA settings.
    for name in list(os.environ):
        if any(word in name.upper() for word in ("API_KEY", "TOKEN", "PASSWORD")) and "LICENSE" not in name.upper():
            os.environ.pop(name, None)
    summary = benchmark.read(root / "campaign-summary.json")
    tasks = {t["challenge_id"]: t for t in benchmark.read(root / "tasks.json")}
    vcs = Path(shutil.which("vcs") or "/usr/local/bin/vcs")
    identity = hashlib.sha256(subprocess.check_output([str(vcs), "-ID"], stderr=subprocess.STDOUT,
                                                       timeout=30) + benchmark.sha(vcs).encode()).hexdigest()
    cache = root / "validation-cache" / identity
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)

    def one(attempt):
        pair = root / f"{attempt['task']}-r1"
        arm = attempt["arm"]
        private = pair / f"private-{arm.lower()}"
        target = private / "evaluation.json"
        if target.exists():
            return
        task = tasks[attempt["task"]]
        try:
            result = evaluate_pair_arm(pair, arm, Path(task["config"]), key_dir / f"{attempt['task']}.json",
                                       cache, include_budget_exceeded=True)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError) as exc:
            result = {"status": "FAIL", "reason": str(exc)}
        private.mkdir(exist_ok=True)
        benchmark.write(target, result)
        print("EVALUATED", attempt["task"], arm, result["status"], flush=True)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(one, summary["attempts"]))


def measured_output(packet, events, config, private):
    """Conservative exact-line observations of completed tool outputs.

    Unknown provider truncation and transformed output are deliberately not
    attributed to an exact source line. This is an observed lower bound, not
    a claim about the provider's full model-visible context.
    """
    lookup = defaultdict(set)
    log_paths = [(packet / "failure.log", "failure.log")]
    for replay in private.glob("replay-*"):
        for path in replay.glob("*.log"):
            log_paths.append((path, f"{replay.name}/{path.name}"))
    for path, label in log_paths:
        for i, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if len(line.strip()) >= 16:
                lookup[line.strip()].add(("LOG", label, i))
    for name in config["patchable_rtl"]:
        for i, line in enumerate((packet / "source" / name).read_text(errors="replace").splitlines(), 1):
            if len(line.strip()) >= 16:
                lookup[line.strip()].add(("RTL", name, i))
    matched = defaultdict(int)
    unique = defaultdict(set)
    count = 0
    unknown_outputs = 0

    def observe(line):
        stripped = line.strip()
        # Accept common line-number and path prefixes from shell tools.
        variants = [stripped, re.sub(r"^(?:[^:\n]+:)?\d+[:\s]+", "", stripped).strip()]
        candidates = next((lookup[v] for v in variants if v in lookup), ())
        categories = {row[0] for row in candidates}
        if len(categories) == 1:
            category = next(iter(categories))
            matched[category] += len(stripped.encode())
            if len(candidates) == 1:
                unique[category].update(candidates)

    def excerpts(value):
        if isinstance(value, dict):
            if value.get("kind") in {"LOG_CONTEXT", "FAILURE"} and isinstance(value.get("content"), dict):
                message = value["content"].get("message")
                if isinstance(message, str):
                    matched["COMPACT_LOG"] += len(message.encode())
            for k, v in value.items():
                if k == "excerpt" and isinstance(v, str):
                    for line in v.splitlines():
                        observe(line)
                elif isinstance(v, (dict, list)):
                    excerpts(v)
        elif isinstance(value, list):
            for item in value:
                excerpts(item)

    for event in events:
        if event.get("type") != "item.completed":
            continue
        item = event.get("item", {})
        if item.get("type") != "command_execution":
            continue
        output = item.get("aggregated_output")
        if not isinstance(output, str):
            unknown_outputs += 1
            continue
        count += len(output.encode())
        for line in output.splitlines():
            observe(line)
            if line.lstrip().startswith("{"):
                try:
                    excerpts(json.loads(line))
                except ValueError:
                    pass
    return {"observed_output_bytes": count, "exact_log_line_bytes_observed": matched["LOG"],
            "compact_log_message_bytes_observed": matched["COMPACT_LOG"],
            "observed_log_payload_bytes": matched["LOG"] + matched["COMPACT_LOG"],
            "exact_rtl_line_bytes_observed": matched["RTL"], "unique_rtl_lines_observed": len(unique["RTL"]),
            "unknown_command_outputs": unknown_outputs,
            "model_visible_log_bytes": UNKNOWN, "model_visible_rtl_lines": UNKNOWN,
            "measurement_scope": "exact matching identifiable tool output only; transformed/truncated context unobserved"}


def collect(root, semantic_reviews=None):
    root = Path(root)
    campaign = benchmark.read(root / "campaign-summary.json")
    tasks = {row["challenge_id"]: row for row in benchmark.read(root / "tasks.json")}
    plan = benchmark.read(root / "plan.json")
    rows = []
    sessions = set()
    semantic_reviews = semantic_reviews or {}
    for attempt in campaign["attempts"]:
        task, arm = tasks[attempt["task"]], attempt["arm"]
        pair = root / f"{task['challenge_id']}-r1"
        private = pair / f"private-{arm.lower()}"
        record = benchmark.read(private / "experiment.json") if (private / "experiment.json").exists() else {}
        evaluation = benchmark.read(private / "evaluation.json") if (private / "evaluation.json").exists() else {}
        validation = {}
        if evaluation.get("validation_path"):
            validation_path = Path(evaluation["validation_path"])
            if benchmark.sha(validation_path) != evaluation["validation_sha256"]:
                raise ValueError("validation digest mismatch")
            validation = benchmark.read(validation_path)
        review = benchmark.read(private / "repair-review.json") if (private / "repair-review.json").exists() else {}
        if review and benchmark.sha(private / "evaluation.json") != review["evaluation_sha256"]:
            raise ValueError("repair review hash mismatch")
        if record:
            if (record.get("model_identifier", plan["model"]) != plan["model"] or
                    record.get("reasoning_effort", plan["effort"]) != plan["effort"] or
                    record.get("budget", plan["budget"]) != plan["budget"] or
                    record.get("packet_sha256", task["packet_sha256"]) != task["packet_sha256"]):
                raise ValueError("experiment manifest differs from preregistration")
        if record.get("session_id") not in (None, UNKNOWN):
            if record["session_id"] in sessions:
                raise ValueError("duplicate model session")
            sessions.add(record["session_id"])
        if record.get("returned_hashes"):
            benchmark.check_tree(private / "returned", record["returned_hashes"])
        event_path = private / "events.jsonl"
        events = []
        if event_path.exists():
            if benchmark.sha(event_path) != record.get("events.jsonl_sha256"):
                raise ValueError("model event log changed")
            for line in event_path.read_text().splitlines():
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
        packet = pair / "trial/packet"
        config = benchmark.read(task["config"])
        profile = benchmark.read(private / "profile.json") if (private / "profile.json").exists() else {}
        totals = profile.get("totals_observed", {})
        if profile and benchmark.sha(private / "profile.json") != record.get("profile.json_sha256"):
            raise ValueError("profile digest mismatch")
        measured = measured_output(packet, events, config, private) if events and packet.exists() else {}
        query_path = private / "hardware-queries.json"
        queries = benchmark.read(query_path) if query_path.exists() else []
        if queries and benchmark.sha(query_path) != record.get("hardware-queries.json_sha256"):
            raise ValueError("query digest mismatch")
        qualified = record.get("status") == "PASS"
        candidate = (private / "returned/candidate.diff").is_file()
        citation = UNKNOWN
        failure_time_accuracy = UNKNOWN
        diagnosis = private / "returned/diagnosis.json"
        if diagnosis.exists():
            try:
                details = benchmark.read(diagnosis).get("diagnosis_details")
                validate_details(details, packet)
                citation = "PASS"
                from runtime.evidence.evidence_store import EvidenceStore
                from runtime.evidence.log_compactor import FAILURES
                from runtime.evidence.log_parser import UNIT_NS
                from decimal import Decimal
                cfg = benchmark.read(task["hardware_config"])
                store = EvidenceStore.from_log(packet, "failure.log", uvm_time_unit=cfg.get("uvm_time_unit"))
                observed = next((e["time_ns"] for e in store.events if e["event_type"] in FAILURES), None)
                reported = details["failure_time"]
                if observed is not None and isinstance(reported, dict):
                    value = Decimal(str(reported["value"])) * Decimal(str(UNIT_NS[reported["unit"]]))
                    failure_time_accuracy = "PASS" if value == Decimal(str(observed)) else "FAIL"
            except (ValueError, TypeError, KeyError):
                citation = "FAIL"
        inp, cached = record.get("input_tokens"), record.get("cached_input_tokens")
        uncached = inp - cached if type(inp) is int and type(cached) is int and 0 <= cached <= inp else UNKNOWN
        strict = evaluation.get("score", {}).get("criteria", {})
        repeated, new = totals.get("repeat_read_bytes"), totals.get("new_read_bytes")
        repeated_ratio = repeated / (repeated + new) if type(repeated) is int and type(new) is int and repeated + new else UNKNOWN
        row = {"task": task["challenge_id"], "arm": arm, "stage": attempt["stage"],
               "model_attempted": record.get("model_attempted", attempt.get("model_attempted", UNKNOWN)),
               "session_id": record.get("session_id", UNKNOWN), "status": record.get("status", "BLOCKED"),
               "repair_status": record.get("repair_status", UNKNOWN), "submitted_status": record.get("submitted_status", UNKNOWN),
               "reproduction": "PASS" if any(stage["status"] == "PASS" for stage in record.get("stages", [])) else UNKNOWN,
               "isolation": record.get("isolation", {}).get("status", UNKNOWN), "candidate": candidate,
               "budget_qualified": qualified, "budget_violation": record.get("budget_violation"),
               "regression": evaluation.get("status", "NOT_RUN"),
               "evaluation_stage_count": len(validation["stages"]) if validation else UNKNOWN,
               "evaluation_eda_seconds": validation.get("telemetry", {}).get("evaluation_eda_runtime_seconds", UNKNOWN),
               "verification_review": review.get("decision", UNKNOWN),
               "verified_repair": review.get("decision") == "PASS" and evaluation.get("status") == "PASS",
               "qualified_verified_repair": qualified and review.get("decision") == "PASS" and evaluation.get("status") == "PASS",
               "strict_root_cause": strict.get("root_cause_class", UNKNOWN),
               "strict_module": strict.get("primary_module", UNKNOWN), "strict_signal": strict.get("primary_signal", UNKNOWN),
               "semantic": semantic_reviews.get(str(diagnosis), UNKNOWN), "citation": citation,
               "observed_failure_time_accuracy": failure_time_accuracy, "actual_internal_root_cycle_accuracy": UNKNOWN,
               "input_tokens": record.get("input_tokens", UNKNOWN), "cached_input_tokens": record.get("cached_input_tokens", UNKNOWN),
               "uncached_input_tokens": uncached, "output_tokens": record.get("output_tokens", UNKNOWN),
               "total_tokens": usage(record) if usage(record) is not None else UNKNOWN,
               "tool_calls": record.get("tool_calls", UNKNOWN), "simulation_count": record.get("simulation_count", UNKNOWN),
               "agent_wall_seconds": record.get("wall_clock_seconds", UNKNOWN),
               "end_to_end_wall_seconds": record.get("end_to_end_wall_seconds", UNKNOWN),
               "eda_seconds": record.get("eda_runtime_seconds", UNKNOWN),
               "hardware_analysis_seconds": record.get("hardware_analysis_seconds", UNKNOWN),
               "analysis_breakdown": record.get("analysis_breakdown", {}),
               "host_peak_rss_kib": record.get("host_peak_rss_kib", UNKNOWN),
               "host_cpu_seconds": record.get("host_cpu_seconds", UNKNOWN),
               "child_cpu_seconds": record.get("child_cpu_seconds", UNKNOWN),
               "gateway_queries": len(queries), "gateway_tool_failures": sum(q.get("status") == "TOOL_FAILURE" for q in queries),
               "gateway_reply_estimated_tokens": sum(q.get("reply_cost_estimate", 0) for q in queries),
               "repeated_read_bytes": repeated if repeated is not None else UNKNOWN,
               "new_read_bytes": new if new is not None else UNKNOWN, "repeated_read_ratio": repeated_ratio,
               **measured}
        rows.append(row)
    per_arm = {}
    metrics = ("input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens", "total_tokens",
               "tool_calls", "simulation_count", "end_to_end_wall_seconds")
    for arm in "ABCD":
        subset = [row for row in rows if row["arm"] == arm and row["model_attempted"] is not False]
        qualified_repairs = sum(row["qualified_verified_repair"] for row in subset)
        totals = {key: sum(row[key] for row in subset) if subset and all(type(row[key]) in (int, float) for row in subset)
                  else UNKNOWN for key in metrics}
        per_arm[arm] = {"attempts": len(subset), "qualified": sum(row["budget_qualified"] for row in subset),
                        "verified_repairs_all": sum(row["verified_repair"] for row in subset),
                        "qualified_verified_repairs": qualified_repairs, "totals": totals,
                        "cost_per_qualified_repair": {key: number / qualified_repairs if qualified_repairs and number != UNKNOWN else UNKNOWN
                                                       for key, number in totals.items()}}
    comparisons = []
    for task in sorted({row["task"] for row in rows}):
        arms = {row["arm"]: row for row in rows if row["task"] == task}
        for left, right in (("A", "D"), ("A", "B"), ("A", "C"), ("C", "D"), ("B", "D")):
            if left not in arms or right not in arms:
                continue
            a, b = arms[left], arms[right]
            deltas = {key: 1-b[key]/a[key] for key in metrics
                      if type(a[key]) in (int, float) and type(b[key]) in (int, float) and a[key] > 0}
            comparisons.append({"task": task, "comparison": f"{right}_vs_{left}",
                                "both_qualified": a["budget_qualified"] and b["budget_qualified"],
                                "actual_reduction": deltas})
    return {"campaign": campaign, "rows": rows, "per_arm": per_arm, "comparisons": comparisons,
            "distinct_defects": len({row["task"] for row in rows}), "actual_cost_currency": UNKNOWN}



def prepare_reviews(root, rubric):
    from runtime.semantic_score import anonymize
    root = Path(root)
    campaign = benchmark.read(root / "campaign-summary.json")
    records = []
    for attempt in campaign["attempts"]:
        pair = root / f"{attempt['task']}-r1"
        private = pair / f"private-{attempt['arm'].lower()}"
        diagnosis = private / "returned/diagnosis.json"
        if not diagnosis.is_file():
            continue
        try:
            validate_details(benchmark.read(diagnosis).get("diagnosis_details"), pair / "trial/packet")
        except (ValueError, TypeError, KeyError):
            continue
        records.append({"diagnosis": str(diagnosis), "challenge_id": attempt["task"],
                        "arm": attempt["arm"], "private": str(private)})
    # Neutral filenames and diagnosis content intentionally omit arm and budget.
    mapping = anonymize(records, rubric, root / "blind-review")
    benchmark.write(root / "blind-review-mapping.json", mapping)
    (root / "blind-review-judgments").mkdir(mode=0o700)
    for identifier, row in mapping["records"].items():
        patch = Path(row["private"]) / "returned/candidate.diff"
        if patch.is_file():
            shutil.copyfile(patch, root / "blind-review" / f"{identifier}.diff")
    return len(records)


def load_reviews(root, rubric):
    from runtime.semantic_score import join_judgments
    root = Path(root)
    mapping = benchmark.read(root / "blind-review-mapping.json")
    reviews = join_judgments(mapping, root / "blind-review", root / "blind-review-judgments", rubric)
    return {record["diagnosis"]: record["judgments"] for record in reviews if record["status"] == "REVIEWED"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--key-dir", type=Path)
    parser.add_argument("--evaluate", action="store_true")
    parser.add_argument("--prepare-reviews", action="store_true")
    parser.add_argument("--rubric", type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.evaluate:
        if not args.key_dir:
            parser.error("--key-dir required")
        evaluate(args.root, args.key_dir, jobs=args.jobs)
    if args.prepare_reviews:
        if not args.rubric:
            parser.error("--rubric required for neutral reviews")
        print("neutral reviews", prepare_reviews(args.root, args.rubric))
    if args.output:
        reviews = load_reviews(args.root, args.rubric) if args.rubric and (args.root / "blind-review-mapping.json").exists() else {}
        benchmark.write(args.output, collect(args.root, reviews))


if __name__ == "__main__":
    main()
