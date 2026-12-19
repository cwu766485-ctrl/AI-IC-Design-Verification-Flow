"""Verify a Phase 17 C/D campaign against the frozen development registration.

This module is outside the frozen analysis implementation. The plan-only
receipt cannot authorize a session. Preflight is model-free.
"""
import argparse
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime.basic_debug import BasicDebug
from runtime.hardware_gateway import HardwareGateway
from runtime.phase16f import canonical_sha, items_from
from runtime.phase16q import QUERIES
from runtime.phase16r import FORMAL
from runtime.phase17 import make_plan, read, sha
from runtime.telemetry import Budget, Telemetry

REGISTRATION = "294379ee0a456574007b045d0c72341a506b209e53c25b290ea3b0c843277078"
REPO = Path(__file__).resolve().parents[1]


def confirm_registration(args):
    if sha(args.plan) != REGISTRATION:
        raise ValueError("unregistered trial plan")
    plan = read(args.plan)
    fresh = make_plan(args.catalog, args.history, args.offline, args.phase9_results)
    # The reporting commit can advance, all runtime sources are byte-bound.
    if {**fresh, "source_commit": plan["source_commit"]} != plan or not fresh["eligible"]:
        raise ValueError("gate, ranking, input or registered trial parameters changed")
    stage = next(s for s in plan["stages"] if s["id"] == "CD")
    if stage["arms"] != ["C", "D"] or stage["split"] != "development":
        raise ValueError("expected a development C/D stage")
    return plan, stage


def derived(task, plan):
    path = Path(task["hardware_config"])
    if task["split"] != "development" or sha(path) != task["hardware_config_sha256"]:
        raise ValueError("wrong split or modified input")
    config = {**read(path), **plan["runtime_policy"]}
    if canonical_sha(config) != plan["development_analysis_config_sha256"][task["challenge_id"]]:
        raise ValueError("wrong runtime policy")
    return config


def stage_config(task, plan, directory):
    """Build an ephemeral catalog row suitable for the existing C/D launcher."""
    config = derived(task, plan)
    name = task["challenge_id"]
    path = directory / (name + ".json")
    if path.resolve().parent != directory.resolve() or directory.resolve().is_relative_to(REPO):
        raise ValueError("private config directory required")
    with path.open("x") as stream:
        json.dump(config, stream, sort_keys=True, separators=(",", ":"))
    path.chmod(0o400)
    digest = sha(path)
    if digest != plan["development_analysis_config_sha256"][name]:
        raise ValueError("serialized config differs from registration")
    return {**task, "hardware_config": str(path), "hardware_config_sha256": digest}


def expected_queries(task, plan, generation):
    raw = generation / (task["challenge_id"] + ".json")
    if sha(raw) != plan["ranking_artifact_sha256"][raw.name]:
        raise ValueError("unsealed task")
    return read(raw)["packets"][FORMAL]["queries"]


def check_response(private, receipt):
    if not re.fullmatch("[a-f0-9]{32}", receipt["id"]) or receipt["status"] != "PASS":
        raise ValueError("invalid gateway receipt")
    path = private / "evidence-responses" / (receipt["id"] + ".json")
    if path.is_symlink() or sha(path) != receipt["reply_sha256"]:
        raise ValueError("gateway response digest mismatch")
    return canonical_sha(read(path))


class NoReplay:
    """No simulator service is needed to submit read-only evidence queries."""

    def poll(self, remaining):
        pass


def exchange_query(gateway, query):
    identifier = f"{len(gateway.receipts):032x}"
    request = gateway.exchange / ("evidence-request-" + identifier)
    with request.open("x") as stream:
        json.dump(query, stream)
    gateway.poll(gateway.telemetry.budget.wall_seconds)
    receipt = gateway.receipts[-1]
    if receipt["id"] != identifier or receipt["request"] != query:
        raise ValueError("wrong request in gateway receipt")
    digest = check_response(gateway.private, receipt)
    reply = gateway.exchange / ("evidence-reply-" + identifier)
    if sha(reply) != receipt["reply_sha256"]:
        raise ValueError("agent and trusted copies differ")
    return read(reply), digest


def probe(task, plan, stage, generation, tmp):
    """Exercise both actual gateway dispatch paths and an empty graph cache."""
    name = task["challenge_id"]
    packet = Path(task["source_trial"]) / "packet"
    if (sha(packet / "challenge.json") != task["packet_sha256"]
            or sha(task["config"]) != task["regression_plan_sha256"]):
        raise ValueError("packet or regression plan changed")
    staged = stage_config(task, plan, tmp)
    cfg = read(staged["hardware_config"])
    expected = expected_queries(task, plan, generation)
    result = {"task": name, "analysis_config_sha256": canonical_sha(cfg)}
    for arm, mode in (("C", "basic"), ("D", "hardware")):
        workspace = tmp / arm
        private = tmp / "pair" / ("private-" + arm)
        private.mkdir(parents=True)
        exchange = workspace / "exchange"
        exchange.mkdir(parents=True)
        telemetry = Telemetry(Budget(**stage["matched_budget"]))
        # No replay service, model process, trusted answer or hidden test.
        gateway = HardwareGateway(packet, cfg, {}, workspace, private, telemetry, NoReplay(), mode=mode)
        debug = gateway.debug
        if arm == "C":
            if type(debug) is not BasicDebug or debug.wave or debug.ranking or hasattr(debug, "graph"):
                raise ValueError("control loaded hardware data")
        else:
            result["ranking_sha256"] = canonical_sha(debug.ranking)
            if result["ranking_sha256"] != plan["candidate_ranking_sha256"][name]:
                raise ValueError("D ranking differs from registered runtime")
        hashes = []
        for index, query in enumerate(QUERIES[:2] if arm == "C" else QUERIES):
            reply, digest = exchange_query(gateway, query if index else {"action": "investigate"})
            if arm == "C" and any(i["kind"] in {"WAVE", "RTL"} for i in items_from(reply)):
                raise ValueError("C received automatic hardware evidence")
            hashes.append(digest)
        if arm == "D" and hashes != [q["reply_sha256"] for q in expected]:
            raise ValueError("D gateway differs from frozen replies")
        result[arm] = hashes
    return result


def task_list(args, stage):
    rows = [t for t in read(args.catalog) if t["split"] == "development"]
    tasks = {t["challenge_id"]: t for t in rows}
    if len(tasks) != len(rows) or not set(stage["tasks"]) <= tasks.keys():
        raise ValueError("missing or duplicate development task")
    return [tasks[k] for k in stage["tasks"]]


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("catalog", "plan", "history", "phase9-results", "offline", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(REPO) or args.output.exists():
        parser.error("fresh private output outside repository required")
    plan, stage = confirm_registration(args)
    generation = Path(read(args.offline)["generation_dir"])
    results = []
    for task in task_list(args, stage):
        with TemporaryDirectory(dir=args.output.parent) as tmp:
            row = probe(task, plan, stage, generation, Path(tmp))
            results.append(row)
            print(row["task"], "control isolated, D ranking and three replies matched", flush=True)
    with args.output.open("x") as f:
        json.dump({"registration": REGISTRATION, "preflight_sha256": sha(__file__),
                   "results": results, "model_sessions": 0}, f, indent=2)


if __name__ == "__main__":
    main()
