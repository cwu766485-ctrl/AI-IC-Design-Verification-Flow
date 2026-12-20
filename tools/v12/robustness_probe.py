"""Post-freeze synthetic robustness diagnostics; no benchmark data is loaded."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from runtime.evidence.evidence_store import EvidenceStore
from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.graph_store import DependencyGraph
from runtime.hardware.rtl_ast import compile_rtl
from runtime.localization.ranking_forensics import key
from runtime.v12.pool import RecoveryBuilder, collect
from runtime.v12.static_localization import localize, walk
from tools.phase16r_wording_probe import probe as legacy_probe


RTL = """module transport(input logic clk, start, release_gate, output logic active);
logic saved;
always_ff @(posedge clk) begin
  if (start) saved <= 1'b1;
  if (release_gate) saved <= 1'b0;
end
assign active = saved;
endmodule
"""
CASE_RTL = """module transport(input logic clk, start, release_gate, output logic active);
logic saved;
always_ff @(posedge clk) begin
  case ({start, release_gate})
    2'b10: saved <= 1'b1;
    2'b01, 2'b11: saved <= 1'b0;
    default: saved <= saved;
  endcase
end
assign active = saved;
endmodule
"""
CHECKER = """module bench;
logic clk, start, release_gate, active;
transport dut(.clk(clk), .start(start), .release_gate(release_gate), .active(active));
initial begin
  start = 1'b1;
  while (dut.active) begin
    $error(\"%s\", \"MESSAGE\");
  end
end
endmodule
"""
WORDING = (
    ("canonical_timeout", "request_id=42 timeout", True),
    ("did_not_finish", "request_id=42 did not finish", True),
    ("deadline_expired", "request_id=42 deadline expired before completion", True),
    ("remains_outstanding", "request_id=42 remains outstanding indefinitely", True),
    ("no_response", "request_id=42 no response after the permitted interval", True),
    ("chinese_timeout", "request_id=42 等待超时，未完成", True),
    ("negated_timeout", "request_id=42 completed; no timeout occurred", False),
    ("timeout_counter_mismatch", "request_id=42 timeout counter mismatch; request completed", False),
    ("non_timeout", "request_id=42 payload mismatch", False),
)
RENAME = {"transport": "unit_b", "start": "p17", "release_gate": "p23", "active": "p31", "saved": "v5", "clk": "p7", "dut": "u9"}


def rename(text, names):
    return re.sub(r"\b\w+\b", lambda match: names.get(match[0], match[0]), text)


def fixture(root, *, rtl=RTL, names=None, message="request_id=42 timeout", metadata="synthetic_A", no_wait=False):
    names = names or {}
    source = root / "source"
    source.mkdir(parents=True)
    (source / "logic.sv").write_text(rename(rtl, names))
    checker = CHECKER.replace("MESSAGE", message)
    if no_wait:
        checker = checker.replace("while (dut.active)", "if (1'b1)")
    checker_file = source / "checker.sv"
    checker_file.write_text(rename(checker, names))
    top = names.get("transport", "transport")
    manifest = CompileManifest.from_vcs(source, ["vcs", "logic.sv"], top, rtl_files=["logic.sv"])
    driver, compilation, report = compile_rtl(source, manifest)
    if report["errors"]:
        raise ValueError("synthetic RTL compilation failed")
    graph = RecoveryBuilder(driver.sourceManager, source).build(compilation.getRoot())
    # Include every RTL line as a fixed toy P0, ordered by physical source location.
    count = len(rtl.splitlines())
    base = [{"path": "logic.sv", "start_line": line, "end_line": line, "rank": line, "score": 0.0} for line in range(1, count + 1)]
    failure = {"source": "source/checker.sv", "line": 7, "event_id": "FAIL", "start_line": 2, "message": message, "time_ns": None}
    launch = {"event_id": "LAUNCH", "start_line": 1, "tag": "request", "message": "request_id=42", "time_ns": None}
    store = EvidenceStore(root, events=[launch, failure])
    debug = SimpleNamespace(graph=graph, wave=None, failure=failure, store=store, observed_failure_time_fs=None,
                            challenge={"challenge_id": metadata, "inputs": ["source/logic.sv", "source/checker.sv"]},
                            config={"compile": {"rtl_files": ["logic.sv"]}})
    result, audit = localize(debug, base)
    priorities = [row.get("ranking_features", {}).get("static_priority") for row in result]
    return {"status": audit["status"], "activated": bool(audit["groups"]), "wait_anchors": len(audit.get("wait_anchors", [])),
            "request_anchors": len(audit.get("request_anchors", [])), "supported_lines": len(audit["groups"]),
            "ranking": [row["start_line"] for row in result], "priorities": priorities,
            "quoted_static_hypotheses": sum(row.get("ranking_features", {}).get("traces", {}).get("static", {}).get("basis") == "STATIC_HYPOTHESIS" for row in result)}


def budget_name_probe():
    # Two equally eligible disconnected control cones. Only the first root
    # fits the artificial edge budget; relabel their names without changing topology.
    def run(names):
        graph = DependencyGraph()
        for i, name in enumerate(names, 1):
            source, target = f"top.{name}_source", f"top.{name}_target"
            for node in (source, target):
                graph.nodes[node] = {"width": 1, "kind": "SIGNAL"}
            graph.edge(source, target, "CONTROL", location={"path": "toy.sv", "start_line": i, "end_line": i})
        roots = sorted((f"top.{n}_target", None) for n in names)
        static, stats = walk(graph, roots, max_edges=1)
        # Identical source line labels and graph topology under renaming.
        slices = [{"nodes": [{"signal": f"top.{n}_target", "select": None} for n in names], "locations": [], "truncated": True}]
        pool, pool_stats = collect(graph, slices, [], max_edges=1)
        return {"static_lines": sorted(span[1] for span in static), "pool_lines": sorted(span[1] for span in pool),
                "static_truncated": stats["truncated"], "pool_truncated": pool_stats["truncated"]}
    a, b = run(["a", "z"]), run(["z", "a"])
    return {"original": a, "renamed": b, "static_invariant": a["static_lines"] == b["static_lines"], "pool_invariant": a["pool_lines"] == b["pool_lines"]}


def run():
    with TemporaryDirectory(prefix="v12-robustness-") as directory:
        root = Path(directory)
        results = []
        for name, message, expected in WORDING:
            actual = fixture(root / name, message=message)
            results.append({"case": name, "expected_activation": expected, **actual})
        canonical = results[0]
        opaque = fixture(root / "opaque", names=RENAME)
        alternative = fixture(root / "case_implementation", rtl=CASE_RTL)
        metadata = fixture(root / "metadata", metadata="unrelated_Z")
        no_wait = fixture(root / "no_wait", no_wait=True)
        return {"legacy_wording": legacy_probe(), "static_wording": results,
                "rename": {"original": canonical, "opaque": opaque, "same_ranking": canonical["ranking"] == opaque["ranking"],
                           "same_priorities": canonical["priorities"] == opaque["priorities"]},
                "alternate_rtl": alternative, "metadata": {"case": metadata, "invariant": all(metadata[k] == canonical[k] for k in metadata)},
                "no_wait": no_wait, "budget_order": budget_name_probe()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run()
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps({"wording_matches": sum(r["activated"] == r["expected_activation"] for r in result["static_wording"]),
                      "wording_cases": len(result["static_wording"]), "rename_same_priorities": result["rename"]["same_priorities"],
                      "metadata_invariant": result["metadata"]["invariant"], "budget_order": result["budget_order"]}, indent=2))


if __name__ == "__main__":
    main()
