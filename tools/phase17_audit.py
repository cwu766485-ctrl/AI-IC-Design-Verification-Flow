"""Replay actual C/D telemetry and delivery receipts without exposing answers."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from runtime.phase9 import usage
from runtime.phase16f import canonical_sha, items_from
from runtime.phase16q import QUERIES
from runtime.phase17 import read, sha, trial_gate
from runtime.telemetry import Budget, Telemetry
from tools.phase17_cd import REGISTRATION


def delivery(private, exchange, rows, expected):
    """Check all recorded bytes, including tool failures and custom requests."""
    prefix = 0
    nbytes = 0
    seen = set()
    first = []
    for i, row in enumerate(rows):
        name = row["id"]
        if not re.fullmatch("[a-f0-9]{32}", name) or name in seen:
            raise ValueError("invalid or repeated receipt")
        seen.add(name)
        request = exchange / ("evidence-request-" + name)
        reply = exchange / ("evidence-reply-" + name)
        trusted = private / "evidence-responses" / (name + ".json")
        if (any(p.is_symlink() for p in (reply, request, trusted))
                or sha(reply) != row["reply_sha256"] or sha(trusted) != row["reply_sha256"]
                or read(request) != row["request"]):
            raise ValueError("response or request mismatch")
        nbytes += trusted.stat().st_size
        query = row["request"]
        if i == 0 and query == {"action": "investigate"}:
            query = QUERIES[0]
        if i == prefix and i < len(expected) and query == QUERIES[i]:
            if canonical_sha(read(trusted)) != expected[i]:
                raise ValueError("registered query response mismatch")
            prefix += 1
            if i == 0:
                first = [item for item in items_from(read(trusted)) if item["kind"] == "RTL"]
    if {p.stem for p in (private / "evidence-responses").glob("*.json")} != seen:
        raise ValueError("incomplete query history")
    cited = None
    ids = private / "hardware-submitted/diagnosis-with-ids.json"
    if ids.exists():
        cited = set(read(ids)["diagnosis_details"]["evidence_ids"])
    top = {item["id"] for item in first if item["content"].get("rank") == 1}
    return {"receipts": len(rows), "wire_bytes": nbytes, "matched_standard_prefix": prefix,
            "first_rtl_count": len(first) if prefix else "NOT_OBSERVED",
            "rank_one_delivered": bool(top) if prefix else "NOT_OBSERVED",
            "rank_one_id_in_submission": bool(cited & top) if cited is not None and top else "NOT_OBSERVED"}


def replay_events(path, record):
    telemetry = Telemetry(Budget(**record["budget"]))
    for line in path.read_text().splitlines():
        telemetry.consume(json.loads(line))
    fresh = telemetry.record(0)
    for key in ("session_id", "input_tokens", "cached_input_tokens", "output_tokens", "tool_calls", "event_count"):
        if record[key] != fresh[key]:
            raise ValueError("event replay mismatch: " + key)
    return usage(fresh)


def exposure(private):
    """Measure exact gateway-only stdout. Pipelines and mixed output stay separate."""
    payloads = Counter(sha(p) for p in (private / "evidence-responses").glob("*.json"))
    matched = total = count = unknown = 0
    for line in (private / "events.jsonl").read_text().splitlines():
        event = json.loads(line)
        item = event.get("item", {})
        if event["type"] != "item.completed" or item.get("type") != "command_execution":
            continue
        data = item.get("aggregated_output")
        if not isinstance(data, str):
            unknown += 1
            continue
        size = len(data.encode())
        total += size
        digest = hashlib.sha256(data.removesuffix("\n").encode()).hexdigest()
        if payloads[digest]:
            matched += size
            count += 1
            payloads[digest] -= 1
    return {"command_output_bytes": total, "exact_gateway_stdout_bytes": matched,
            "exact_gateway_outputs": count, "unmeasured_outputs": unknown}


def citation_overlap(pair):
    """Compare both submissions to D's first spans only after the pair has stopped."""
    hardware = pair / "private-d"
    queries = read(hardware / "hardware-queries.json")
    if not queries or queries[0]["request"] not in ({"action": "investigate"}, QUERIES[0]):
        return "NOT_OBSERVED"
    packet = read(hardware / "evidence-responses" / (queries[0]["id"] + ".json"))
    spans = [i for i in items_from(packet) if i["kind"] == "RTL"]

    def intersects(a, b):
        return (a["path"] == b["path"]
                and max(a["start_line"], b["start_line"]) <= min(a["end_line"], b["end_line"]))

    output = {}
    for arm in "CD":
        private = pair / ("private-" + arm.lower())
        returned = private / "returned/diagnosis.json"
        if not returned.is_file():
            output[arm] = "NOT_OBSERVED"
            continue
        if sha(returned) != read(private / "experiment.json")["returned_hashes"]["diagnosis.json"]:
            raise ValueError("changed diagnosis")
        refs = read(returned)["diagnosis_details"]["supporting_evidence"]
        positions = [i["content"]["rank"] for i in spans
                     if any(intersects(i["content"]["citation"], ref) for ref in refs)]
        top = [i["content"]["citation"] for i in spans if i["content"]["rank"] == 1]
        identifiers = private / "hardware-submitted/diagnosis-with-ids.json"
        used = set(read(identifiers)["diagnosis_details"]["evidence_ids"]) if identifiers.exists() else set()
        delivered, cited = [], []
        for index, query in enumerate(read(private / "hardware-queries.json"), 1):
            response = read(private / "evidence-responses" / (query["id"] + ".json"))
            for item in items_from(response):
                if item["kind"] not in {"RTL", "CITATION"}:
                    continue
                ref = item["content"].get("citation", item["content"])
                if any(intersects(t, ref) for t in top):
                    delivered.append(index)
                    if item["id"] in used and ref in refs:
                        cited.append(index)
        output[arm] = {
            "overlap_ranks": positions,
            "directly_cited_ranks": [i["content"]["rank"] for i in spans
                                     if i["id"] in used and i["content"]["citation"] in refs],
            "first_top_overlap_query": min(delivered, default="NOT_OBSERVED"),
            "first_cited_top_overlap_query": min(cited, default="NOT_OBSERVED"),
        }
    return output


def audit(root, approval):
    reg = root.with_name(root.name + "-preregistered") / "receipt.json"
    bound = read(reg)
    grant = read(approval)
    if (bound["registration"] != REGISTRATION or bound["approval_sha256"] != sha(approval)
            or any(bound[k] != v for k, v in grant.items())
            or grant["campaign"] != str(root) or grant["authorization"] != "APPROVED"
            or approval.with_suffix(".consumed").read_text() != sha(reg)):
        raise ValueError("unbound approval or registration")
    stage = bound["stage_config"]
    plan = read(root / "plan.json")
    summary = read(root / "campaign-summary.json")
    expected = [(name, a) for name in stage["tasks"] for a in stage["arms"]]
    attempts = summary["attempts"]
    actual = [(a["task"], a["arm"]) for a in attempts]
    if (actual != expected[:len(actual)] or len(actual) > grant["max_attempts"]
            or len(expected) - len(actual) != summary["not_started"]
            or plan["budget"] != stage["matched_budget"] or plan["soft_total_tokens"] != grant["soft_total_tokens"]):
        raise ValueError("trial order or budget drift")
    probes = {r["task"]: r for r in bound["bound"]}
    tasks = {t["challenge_id"]: t for t in read(root / "tasks.json")}
    output = []
    overlap = {}
    known = missing = 0
    sessions = set()
    for index, (name, arm) in enumerate(actual):
        pair = root / (name + "-r1")
        private = pair / ("private-" + arm.lower())
        exchange = pair / ("arm-" + arm.lower()) / "exchange"
        record = read(private / "experiment.json")
        for fn in ("events.jsonl", "hardware-queries.json", "launch.json", "isolation.json"):
            if sha(private / fn) != record[fn + "_sha256"]:
                raise ValueError("changed trial record")
        config = probes[name]["analysis_config_sha256"]
        if (record["model_identifier"] != bound["model"] or record["reasoning_effort"] != bound["effort"]
                or record["packet_sha256"] != tasks[name]["packet_sha256"]
                or record["budget"] != stage["matched_budget"] or record["arm"] != arm
                or record["evidence_mode"] != {"C": "basic", "D": "hardware"}[arm]
                or sha(tasks[name]["hardware_config"]) != config or record["hardware_config_sha256"] != config):
            raise ValueError("trial configuration drift")
        if record["session_id"] in sessions:
            raise ValueError("repeated session")
        sessions.add(record["session_id"])
        reserve = (2 if arm == "C" else 1) * stage["reserves"][name]
        if missing or known + reserve > grant["soft_total_tokens"]:
            raise ValueError("launch after missing usage or insufficient reserve")
        count = replay_events(private / "events.jsonl", record)
        if count != attempts[index]["actual_tokens"]:
            raise ValueError("attempt cost mismatch")
        known += count or 0
        missing += int(count is None)
        report = delivery(private, exchange, read(private / "hardware-queries.json"), probes[name][arm])
        output.append({"task": name, "arm": arm, "total_tokens": count if count is not None else "UNKNOWN",
                       "experiment_sha256": sha(private / "experiment.json"), **report, **exposure(private)})
        if arm == "D":
            overlap[name] = citation_overlap(pair)
            gate = root / ("CD-" + name + "-gate.json")
            passed, reason = trial_gate(read(pair / "private-c/experiment.json"), record)
            if gate.exists() and read(gate) != {"proceed": passed, "reason": reason}:
                raise ValueError("pair gate differs from original trial gate")
            if index + 1 < len(actual) and (not passed or not gate.exists()):
                raise ValueError("expanded after failed or missing gate")
    if (known, missing) != (summary["known_actual_tokens"], summary["unknown_usage"]):
        raise ValueError("campaign accounting mismatch")
    return {"registration_sha256": sha(reg), "campaign_sha256": sha(root / "campaign-summary.json"),
            "known_tokens": known, "unknown_usage": missing, "not_started": summary["not_started"],
            "attempts": output, "cited_overlapping_D_initial_ranks": overlap}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--approval", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.root.resolve(), args.approval), indent=2))
