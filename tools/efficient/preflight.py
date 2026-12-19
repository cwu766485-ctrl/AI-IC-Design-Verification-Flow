"""Model-free cold C/D probes bound to the existing R12 ranking and E5 replies."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time

from runtime.campaign_evaluator import benchmark
from runtime.evidence.context_budget import cost
from runtime.phase16f import canonical_sha
from runtime.phase16q import QUERIES
from runtime.phase17 import read, sha
from runtime.telemetry import Budget, Telemetry
from tools.phase17_cd import (REGISTRATION, REPO, NoReplay, confirm_registration, derived,
                              exchange_query, expected_queries, task_list)
from tools.efficient.brief import build, fingerprints
from tools.efficient.launch import CLIENT, Gateway, PROMPT


def source():
    return {p.name: sha(p) for p in sorted(CLIENT.parent.glob("*.py"))}


def probe(task, plan, stage, generation, directory):
    name = task["challenge_id"]
    packet = Path(task["source_trial"]) / "packet"
    config = derived(task, plan)
    expected = expected_queries(task, plan, generation)
    row = {"task": name, "packet": sha(packet / "challenge.json"),
           "config": canonical_sha(config), "client": sha(CLIENT)}
    if row["packet"] != task["packet_sha256"] or sha(task["config"]) != task["regression_plan_sha256"]:
        raise ValueError("changed trial seal")
    for mode in ("basic", "hardware"):
        started = time.monotonic()
        view = build(packet, config, directory / "cold", mode)
        stamps = fingerprints(view)
        brief = view.query({"action": "brief"})
        stamps.update(brief_sha256=canonical_sha(brief), brief_bytes=cost(brief),
                      raw_bytes=cost(view.first), aliases=len(view.aliases),
                      seconds=round(time.monotonic()-started, 3))
        if mode == "basic":
            if view.debug.wave or view.debug.ranking or hasattr(view.debug, "graph"):
                raise ValueError("hardware information in control")
        else:
            if stamps["ranking_sha256"] != plan["candidate_ranking_sha256"][name]:
                raise ValueError("R12 ranking drift")
            view.debug.init_delivery_state()
            replies = [canonical_sha(view.debug.query(q)) for q in QUERIES]
            if replies != [q["reply_sha256"] for q in expected]:
                raise ValueError("E5 drift")
            stamps["e5_queries"] = replies
        row[mode] = stamps
        del view
    benchmark.write(directory / "delivery.json", row)
    # Exercise the same asynchronous gateway with a second empty cache.
    for mode in ("basic", "hardware"):
        workspace = directory / (mode + "-arm")
        private = directory / (mode + "-private")
        private.mkdir()
        (workspace / "exchange").mkdir(parents=True)
        gateway = Gateway(packet, config, {}, workspace, private,
                          Telemetry(Budget(**stage["matched_budget"])), NoReplay(), mode=mode)
        _, digest = exchange_query(gateway, {"action": "brief"})
        if digest != row[mode]["brief_sha256"]:
            raise ValueError("asynchronous delivery drift")
        row[mode]["gateway"] = read(private / "performance.json")
    return row


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("catalog", "plan", "history", "phase9-results", "offline", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(REPO) or args.output.exists():
        parser.error("fresh private destination required")
    plan, stage = confirm_registration(args)
    generation = Path(read(args.offline)["generation_dir"])
    rows = []
    before = source()
    for task in task_list(args, stage):
        with TemporaryDirectory(dir=args.output.parent) as tmp:
            row = probe(task, plan, stage, generation, Path(tmp))
            rows.append(row)
            print(row["task"], row["hardware"]["gateway"], flush=True)
    if before != source():
        raise ValueError("implementation changed during preflight")
    benchmark.write(args.output, {"registration": REGISTRATION, "model_sessions": 0, "results": rows,
                                  "source": before, "prompt": canonical_sha(PROMPT),
                                  "commit": subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip()})


if __name__ == "__main__":
    main()
