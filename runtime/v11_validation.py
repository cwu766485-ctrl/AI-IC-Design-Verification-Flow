"""Trusted offline Phase 1–2 acceptance against the six frozen V1 tasks.

The catalog, raw artifacts and output directory belong to the evaluator.
The report contains counts and compile diagnostics totals only.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from runtime.diagnosis import validate_details
from runtime.evidence.evidence_store import EvidenceStore
from runtime.evidence.log_compactor import FAILURES, compact
from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl

# DUT elaboration options transcribed from the original public testbenches.
TOPS = {
    "task01": ("ai_accel_compute_cluster", {"ENABLE_CNM": "1", "ENABLE_MATRIX_B_CACHE": "1"}),
    "task02": ("ai_accel_compute_cluster", {"ENABLE_CNM": "1", "ENABLE_MATRIX_B_CACHE": "1"}),
    "task03": ("ai_accel_compute_cluster", {"ENABLE_CNM": "1", "ENABLE_MATRIX_B_CACHE": "1"}),
    "task04": ("dsm_axis14_to_core8_cdc", {}),
    "task05": ("dsm_async_fifo", {"DATA_W": "16", "ADDR_W": "3"}),
    "task06": ("CoherentCacheSubsystem", {}),
}


def validate(tasks, output):
    from runtime.hardware.signal_dependency import build

    output.mkdir(mode=0o700)
    rows = []
    if sorted(task["challenge_id"] for task in tasks) != sorted(TOPS):
        raise ValueError("expected the six V1 task IDs")
    for task in tasks:
        identifier = task["challenge_id"]
        packet = Path(task["source_trial"]) / "packet"
        challenge = json.loads((packet / "challenge.json").read_text())
        for name, digest in challenge["inputs"].items():
            path = packet / name
            if not path.resolve().is_relative_to(packet.resolve()) or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"packet digest mismatch: {identifier}")
        root = packet / "source"
        cfg = json.loads(Path(task["config"]).read_text())
        store = EvidenceStore.from_log(packet, "failure.log",
                                       uvm_time_unit="ps" if identifier in {"task01", "task02", "task03"} else None)
        store.write(output / f"{identifier}-index.json")
        summary = compact(store)
        text = json.dumps(summary, separators=(",", ":"), ensure_ascii=False)
        (output / f"{identifier}-compact.json").write_text(text)
        raw = (packet / "failure.log").read_bytes()
        lines = raw.decode(errors="replace").splitlines()
        # Independently match V1's registered failure signature on raw source.
        pattern = re.compile(cfg["failure_signature"], re.M)
        annotated = {i for i, line in enumerate(lines, 1) if pattern.search(line)}
        # UVM's end-of-run count by ID is a summary record, also preserved.
        recovered = set()
        exact = 0
        failure_citations = []
        visible = {group["first"]["event_id"] for group in summary["groups"]}
        visible.update(e["event_id"] for e in summary["failure_context"])
        for group in summary["groups"]:
            visible.update(group.get("event_ids", []))
        for event in store.events:
            citation = store.resolve(event["event_id"])
            start, end = event["start_line"], event["end_line"]
            exact += citation["excerpt"] == "\n".join(lines[start-1:end])
            if event["event_type"] in FAILURES:
                failure_citations.append(citation)
            if event["event_id"] in visible and event["event_type"] in FAILURES | {"SUMMARY"}:
                recovered.update(range(start, end+1))
        recall = len(annotated & recovered)
        # Exercise the original V1 evidence contract using deterministic citations.
        validate_details({"first_failure_cycle": "UNKNOWN", "failure_time": "UNKNOWN",
                          "root_cause": "offline citation validation", "proposed_fix": "offline validation",
                          "causal_propagation": ["offline validation"], "related_signals": ["UNKNOWN"],
                          "confidence": 0, "supporting_evidence": failure_citations}, packet)
        files = [name.removeprefix("source/") for name in challenge["inputs"]
                 if (name.startswith("source/rtl/") or name.startswith("source/dsm_"))
                 and Path(name).suffix in {".v", ".sv"}]
        top, parameters = TOPS[identifier]
        manifest = CompileManifest.from_vcs(root, challenge["commands"][0], top, rtl_files=files,
                                            parameters=parameters)
        driver, compilation, report = compile_rtl(root, manifest)
        if report["errors"]:
            raise ValueError(f"{identifier}: {report['errors']} elaboration errors")
        graph = build(compilation, driver.sourceManager, root)
        graph.write(output / f"{identifier}-graph.json", report)
        record = {"task": identifier, "log_bytes": len(raw), "compact_bytes": len(text.encode()),
                  "events": len(store.events), "exact_citations": exact,
                  "validated_failure_citations": len(failure_citations), "annotated_lines": len(annotated),
                  "recalled_lines": recall, "rtl_files": len(manifest.files), "top": top,
                  "parameters": parameters, "elaboration_errors": report["errors"],
                  "diagnostics": len(report["diagnostics"]), "nodes": len(graph.nodes),
                  "edges": dict(Counter(edge["kind"] for edge in graph.edges))}
        rows.append(record)
        print(json.dumps(record), flush=True)
    result = {"rows": rows, "phase1_pass": all(r["annotated_lines"] > 0 and
              r["annotated_lines"] == r["recalled_lines"] and r["events"] == r["exact_citations"] for r in rows)
              and all(r["compact_bytes"] <= r["log_bytes"] * .05 for r in rows if r["task"] == "task02"),
              "phase2_elaboration_pass": all(r["elaboration_errors"] == 0 for r in rows)}
    (output / "summary.json").write_text(json.dumps(result, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = validate(json.loads(args.catalog.read_text()), args.output)
    if not result["phase1_pass"] or not result["phase2_elaboration_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
