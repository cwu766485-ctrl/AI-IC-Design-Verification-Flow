"""Trace where development-set localization coverage is lost, using frozen public inputs."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path

from runtime.hardware_debug import HardwareDebug
from runtime.localization.suspicious_rtl import evaluate_ranking


def trace(task, output):
    config = Path(task["hardware_config"])
    if hashlib.sha256(config.read_bytes()).hexdigest() != task["hardware_config_sha256"]:
        raise ValueError("analysis manifest changed")
    packet = Path(task["source_trial"]) / "packet"
    debug = HardwareDebug(packet, json.loads(config.read_text()))
    graph = [row["location"] for row in debug.graph.edges if row.get("location")]
    graph.extend(
        row["source"]
        for row in debug.graph.constructs
        if row.get("source") and row["kind"] == "ASSIGNMENT"
    )
    sliced = [row for s in debug.slices for row in s["locations"]]
    packets = [debug.query({"action": "analyze"})["packet"]]
    packets.extend(debug.query({"action": "evidence", "level": level}) for level in ("L1", "L2"))
    delivered = []
    for packet_result in packets:
        for item in packet_result["items"]:
            if item["kind"] == "RTL":
                ref = item["content"]["citation"]
                delivered.append(
                    {
                        "path": ref["path"].removeprefix("source/"),
                        "start_line": ref["start_line"],
                        "end_line": ref["end_line"],
                    }
                )
    raw = {
        "graph": graph,
        "slice": sliced,
        "ranking": debug.ranking,
        "packet": delivered,
        "seeds": debug.seeds,
        "truncated_slices": sum(s["truncated"] for s in debug.slices),
        "total_lines": sum(
            len((packet / "source" / name).read_text(errors="replace").splitlines())
            for name in debug.config["compile"]["rtl_files"]
        ),
    }
    (output / f"{task['challenge_id']}-trace.json").write_text(json.dumps(raw))
    return task["challenge_id"]


def intersects(a, b):
    return (
        a["path"] == b["path"] and a["start_line"] <= b["end_line"] and b["start_line"] <= a["end_line"]
    )


def agent_observation(task, labels, campaign):
    private = campaign / f"{task}-r1/private-d"
    if not (private / "experiment.json").exists():
        return {"status": "NOT_RUN", "observed_relevant_spans": 0}
    # Only exact excerpts from completed tool output are credited, including
    # direct public RTL reads; absence is not proof that the model never saw it.
    events = []
    for line in (private / "events.jsonl").read_text().splitlines():
        item = json.loads(line).get("item", {})
        if item.get("type") == "command_execution" and isinstance(item.get("aggregated_output"), str):
            events.append(item["aggregated_output"])
    source = campaign / f"{task}-r1/trial/packet/source"
    hits = 0
    for label in labels:
        lines = (
            (source / label["path"])
            .read_text(errors="replace")
            .splitlines()[label["start_line"] - 1 : label["end_line"]]
        )
        exact = [line.strip() for line in lines if len(line.strip()) >= 16]
        if any(line in output for line in exact for output in events):
            hits += 1
    return {"status": "OBSERVED" if hits else "UNKNOWN", "observed_relevant_spans": hits}


def audit(catalog, annotations, output, campaign, jobs):
    tasks = [task for task in json.loads(catalog.read_text()) if task["split"] == "development"]
    if len(tasks) != 6:
        raise ValueError("six development tasks required")
    output.mkdir(mode=0o700)
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(trace, task, output) for task in tasks]
        identifiers = [f.result() for f in futures]
    # Open annotations only after generation of every trace.
    labels = json.loads(annotations.read_text())
    result = []
    for identifier in identifiers:
        data = json.loads((output / f"{identifier}-trace.json").read_text())
        row = {
            "task": identifier,
            "annotated_spans": len(labels[identifier]),
            "truncated_slices": data["truncated_slices"],
        }
        for stage in ("graph", "slice", "ranking", "packet"):
            row[stage] = sum(
                any(intersects(span, label) for span in data[stage]) for label in labels[identifier]
            )
        row["rank"] = evaluate_ranking(data["ranking"], labels[identifier], data["total_lines"])
        row["agent"] = agent_observation(identifier, labels[identifier], campaign)
        result.append(row)
    (output / "summary.json").write_text(json.dumps(result, indent=2))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("catalog", "annotations", "output", "campaign"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--jobs", type=int, default=3)
    a = p.parse_args()
    print(json.dumps(audit(a.catalog, a.annotations, a.output, a.campaign, a.jobs), indent=2))


if __name__ == "__main__":
    main()
