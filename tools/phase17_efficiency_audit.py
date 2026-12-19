"""Replay and summarize an efficiency campaign without exporting private material."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from runtime.phase17 import read, sha, trial_gate
from tools.efficient.trial import RESERVES, required
from tools.phase17_audit import delivery, exposure, replay_events
from tools.phase17_cd import check_response


def evidence(private, exchange, queries):
    wire = delivery(private, exchange, queries, [])
    stats = {k: wire[k] for k in ("receipts", "wire_bytes")}
    stats["budget_rejections"] = sum(q["status"] == "BUDGET_EXCEEDED" for q in queries)
    stats["tool_failures"] = sum(q["status"] == "TOOL_FAILURE" for q in queries)
    stats["observed_command_bytes"] = exposure(private)["command_output_bytes"]
    stats["actions"] = {name: sum(q["request"].get("action")==name for q in queries)
                        for name in ("brief", "cite", "expand", "investigate", "batch", "validate", "submit")}
    if not queries or queries[0]["request"] != {"action":"brief"}:
        return {**stats, "initial_delivery": "NOT_OBSERVED"}
    stats["brief_sha256"] = check_response(private, queries[0])
    response = private / "evidence-responses" / (queries[0]["id"]+".json")
    text = read(response)["text"]
    ids = read(private / "hardware-submitted/diagnosis-with-ids.json")["diagnosis_details"]["evidence_ids"] \
        if (private / "hardware-submitted/diagnosis-with-ids.json").is_file() else []
    ranked = re.findall(r"^(E\d+) hypothesis #(\d+)\b", text, re.M)
    brief = set(re.findall(r"^(E\d+) ", text, re.M))
    commands, output_bytes = Counter(), Counter()
    seen = False
    for line in (private / "events.jsonl").read_text().splitlines():
        event = json.loads(line)
        item = event.get("item", {})
        if event.get("type") != "item.completed" or item.get("type") != "command_execution":
            continue
        # The category names are fixed. Never export model-generated commands,
        # paths or text. A composite shell call belongs to its first client verb.
        match = re.search(r"\./aicflow (start|lines|find|focus|repair|finish|patch|submit|expand|state|validate|estimate)\b",
                          item.get("command") or "")
        label = match[1] if match else "other"
        commands[label] += 1
        output = item.get("aggregated_output")
        if isinstance(output, str):
            output_bytes[label] += len(output.encode())
            seen |= text in output
    stats["observed_shell_commands_by_first_verb"] = dict(commands)
    stats["observed_bytes_by_first_verb"] = dict(output_bytes)
    return {**stats, "initial_bytes": response.stat().st_size,
            "whole_brief_in_observed_stdout": seen, "cited_ids": len(set(ids)),
            "cited_from_initial": len(set(ids)&brief), "initial_rank_count": len(ranked),
            "cited_initial_ranks": [int(rank) for identifier, rank in ranked if identifier in ids]}


def audit(root, approval, preflight):
    root = root.resolve()
    reg = root.with_name(root.name+"-preregistered") / "receipt.json"
    bound, probe, grant = read(reg), read(preflight), read(approval)
    if (grant != required(root, preflight, probe["commit"]) or bound["approval_sha256"] != sha(approval)
            or approval.with_suffix(".consumed").read_text() != sha(reg)
            or any(bound[k] != v for k,v in grant.items())
            or bound["bound"] != probe["results"] or bound["source"] != probe["source"]):
        raise ValueError("registration changed")
    expected = [(name,arm) for name in RESERVES for arm in ("C","D")]
    run = read(root / "campaign-summary.json")
    launched = [(a["task"],a["arm"]) for a in run["attempts"]]
    if launched != expected[:len(launched)] or run["not_started"] != len(expected)-len(launched):
        raise ValueError("unexpected schedule")
    known = missing = 0
    rows, sessions = [], set()
    for index,(name,arm) in enumerate(launched):
        if known + (2 if arm=="C" else 1)*RESERVES[name] > grant["soft_total_tokens"] or missing:
            raise ValueError("unreserved attempt")
        if index and arm == "C" and not read(root/f"CD-{launched[index-1][0]}-gate.json")["proceed"]:
            raise ValueError("launch after stop")
        pair = root/(name+"-r1")
        private = pair/("private-"+arm.lower())
        record = read(private/"experiment.json")
        stamp = next(t for t in bound["bound"] if t["task"]==name)
        mode = {"C":"basic","D":"hardware"}[arm]
        match = {"model_identifier":bound["model"], "reasoning_effort":bound["effort"],
                 "hardware_config_sha256":stamp["config"], "evidence_mode":mode,
                 "packet_sha256":stamp["packet"], "hardware_client_sha256":stamp["client"],
                 "budget":bound["budget"], "arm":arm}
        if any(record[k] != v for k,v in match.items()) or record["session_id"] in sessions:
            raise ValueError("inconsistent or duplicate session")
        sessions.add(record["session_id"])
        for key in ("events.jsonl","hardware-queries.json","launch.json","profile.json","isolation.json"):
            if sha(private/key) != record[key+"_sha256"]:
                raise ValueError("changed receipt")
        usage = replay_events(private/"events.jsonl",record)
        if usage != run["attempts"][index]["actual_tokens"]:
            raise ValueError("provider usage mismatch")
        known += usage or 0
        missing += int(usage is None)
        perf = read(private/"performance.json")
        info = evidence(private, pair/("arm-"+arm.lower())/"exchange", read(private/"hardware-queries.json"))
        if (info.get("brief_sha256") != stamp[mode]["brief_sha256"]
                or any(perf[k] != stamp[mode][k] for k in ("ranking_sha256","initial_sha256"))):
            raise ValueError("evidence or ranking drift")
        if record.get("submitted_status") == "PATCH_SUBMITTED" and not (pair/"binding.json").is_file():
            raise ValueError("missing submitted pair binding")
        if (pair/"binding.json").exists():
            binding = read(pair/"binding.json")[arm]
            if (binding["measurement"] != sha(private/"experiment.json")
                    or binding["performance"] != sha(private/"performance.json")):
                raise ValueError("altered measured timings")
        rows.append({"task": name, "arm": arm, "usage": usage, "evidence":info,
                     "experiment_sha256":sha(private/"experiment.json"), "analysis":perf})
        if arm=="D":
            passed = trial_gate(read(pair/"private-c/experiment.json"),record)[0]
            if read(root/f"CD-{name}-gate.json")["proceed"] and not passed:
                raise ValueError("premature expansion")
    if known != run["known_actual_tokens"] or missing != run["unknown_usage"]:
        raise ValueError("total usage drift")
    return {"commit":probe["commit"], "registration":sha(reg),"preflight_sha256":sha(preflight),
            "approval_sha256":sha(approval),"summary_sha256":sha(root/"campaign-summary.json"),
            "known_tokens":known, "unknown_usage":missing,"not_started":run["not_started"], "rows":rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root","approval","preflight"):
        parser.add_argument("--"+name,type=Path,required=True)
    print(json.dumps(audit(**vars(parser.parse_args())),indent=2))
