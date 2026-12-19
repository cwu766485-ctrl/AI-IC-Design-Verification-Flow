"""Produce compact summaries while keeping every event resolvable by ID."""
import argparse
import json
from pathlib import Path

from runtime.evidence.evidence_store import EvidenceStore
from runtime.evidence.failure_signature import signature

FAILURES = {"FAILURE", "SCOREBOARD_MISMATCH", "ASSERTION_FAILURE"}


def compact_event(event):
    return {key: value for key, value in event.items() if value is not None and value != []}


def compact(store):
    groups = {}
    events = store.events
    context_indices = set()
    for index, event in enumerate(events):
        if event["event_type"] in FAILURES:
            context_indices.update(range(max(0, index-1), min(len(events), index+2)))
        if event["event_type"] == "OTHER":
            continue
        key = signature(event)
        if key not in groups:
            groups[key] = {"first": compact_event(event), "last_id": event["event_id"], "occurrences": 0}
        group = groups[key]
        group["occurrences"] += 1
        group["last_id"] = event["event_id"]
        if event["event_type"] in FAILURES:
            group.setdefault("event_ids", []).append(event["event_id"])
    representatives = {group["first"]["event_id"] for group in groups.values()}
    return {"schema_version": 1, "groups": list(groups.values()),
            "failure_context": [compact_event(events[i]) for i in sorted(context_indices)
                                if events[i]["event_id"] not in representatives],
            "indexed_events": len(events)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--log", default="failure.log")
    parser.add_argument("--uvm-time-unit", choices=("fs", "ps", "ns", "us", "ms", "s"))
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--resolve")
    actions.add_argument("--materialize", type=Path, help="diagnosis JSON containing Evidence IDs")
    actions.add_argument("--source-span", nargs=3, metavar=("PATH", "START", "END"))
    args = parser.parse_args()
    if args.resolve:
        print(json.dumps(EvidenceStore.load(args.root, args.index).resolve(args.resolve), ensure_ascii=False))
        return
    if args.output is None:
        parser.error("--output is required for extraction or materialization")
    if args.materialize:
        from runtime.diagnosis import validate_details
        from runtime.evidence.excerpt_resolver import materialize_details
        store = EvidenceStore.load(args.root, args.index)
        diagnosis = json.loads(args.materialize.read_text())
        diagnosis["diagnosis_details"] = materialize_details(diagnosis["diagnosis_details"], store)
        validate_details(diagnosis["diagnosis_details"], args.root)
        with args.output.open("x") as stream:
            json.dump(diagnosis, stream, indent=2)
        return
    if args.source_span:
        store = EvidenceStore.load(args.root, args.index)
        path, start, end = args.source_span
        identifier = store.add_span(path, int(start), int(end))
        store.write(args.output)
        print(identifier)
        return
    store = EvidenceStore.from_log(args.root, args.log, uvm_time_unit=args.uvm_time_unit)
    store.write(args.index)
    with args.output.open("x") as stream:
        json.dump(compact(store), stream, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
