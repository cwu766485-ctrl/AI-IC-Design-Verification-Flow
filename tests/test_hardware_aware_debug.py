import json
from pathlib import Path

import pytest

from runtime.evidence.evidence_store import EvidenceStore
from runtime.evidence.excerpt_resolver import materialize_details
from runtime.evidence.log_compactor import compact
from runtime.profiling import Profile


def test_profile_counts_observed_reads_and_output(tmp_path):
    (tmp_path / "rtl.sv").write_text("one\ntwo\nthree\n")
    profile = Profile(tmp_path)
    for identifier, command in (("a", "cat bundle/input/rtl.sv"),
                                ("b", "nl -ba bundle/input/rtl.sv | sed -n '2,3p'")):
        event = {"type": "item.completed", "item": {"type": "command_execution",
                 "id": identifier, "command": command, "exit_code": 0, "aggregated_output": "中文"}}
        profile.consume(event)
        profile.consume(event)
    report = profile.record()
    assert report["totals_observed"]["output_characters"] == 4
    assert report["totals_observed"]["output_bytes"] == 12
    assert report["totals_observed"]["new_read_bytes"] == 14
    assert report["totals_observed"]["repeat_read_bytes"] == 10
    assert report["model_calls"] == "UNKNOWN"


def test_evidence_exact_resolution_and_compaction(tmp_path):
    log = tmp_path / "failure.log"
    log.write_text("UVM_INFO a.sv(2) @ 10: env [LAUNCH] transaction\n" * 1000 +
                   "UVM_ERROR sb.sv(9) @ 2000: env [MISMATCH] expected=0x38 actual=0x00\n" +
                   'Fatal: "tb.sv", 14: tb: at time 28000 ps\n  assertion failure\n')
    store = EvidenceStore.from_log(tmp_path, "failure.log", uvm_time_unit="ps")
    failure = store.events[-2]
    assert failure["event_type"] == "SCOREBOARD_MISMATCH"
    assert failure["time_ns"] == 2 and failure["cycle"] is None
    assert failure["expected"] == "0x38"
    assert store.events[-1]["event_type"] == "ASSERTION_FAILURE"
    result = compact(store)
    assert len(json.dumps(result)) < log.stat().st_size * .05
    assert result["groups"][0]["occurrences"] == 1000
    index = tmp_path / "index.json"
    store.write(index)
    loaded = EvidenceStore.load(tmp_path, index)
    citation = materialize_details({"supporting_evidence": [{"evidence_id": failure["event_id"]}]}, loaded)
    assert citation["supporting_evidence"][0]["excerpt"] == log.read_text().splitlines()[-3]
    log.write_text("changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        loaded.resolve(failure["event_id"])


def test_elaborated_graph(tmp_path):
    pytest.importorskip("pyslang")
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl
    from runtime.hardware.signal_dependency import build
    from runtime.hardware.graph_store import DependencyGraph

    (tmp_path / "rtl.sv").write_text("""
module child #(parameter W=4)(input logic clk,rst_n,valid_i,ready_i,
    input logic [W-1:0] data_i, output logic [W-1:0] data_o);
    logic [W-1:0] data_q;
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) data_q <= '0;
        else if (valid_i && ready_i) data_q <= data_i;
    assign data_o = data_q;
endmodule
module top #(parameter W=8)(input logic clk,rst_n,v,r,
    input logic [W-1:0] d, output wire [3:0] o);
    if (W >= 4) begin : g
        child #(.W(4)) u(clk,rst_n,v,r,d[3:0],o);
    end
endmodule
""")
    (tmp_path / "files.f").write_text("rtl.sv\n")
    manifest = CompileManifest.from_vcs(tmp_path, ["vcs", "-f", "files.f"], "top",
                                        rtl_files=["rtl.sv"], parameters={"W": "12"})
    driver, compilation, report = compile_rtl(tmp_path, manifest)
    assert report["errors"] == 0
    graph = build(compilation, driver.sourceManager, tmp_path)
    q = "top.g.u.data_q"
    assert graph.nodes["top.W"]["value"] == "12"
    assert graph.nodes[q]["register"]
    edges = {(e["source"], e["target"], e["kind"]) for e in graph.edges}
    assert ("top.g.u.data_i", q, "SEQUENTIAL") in edges
    assert ("top.g.u.rst_n", q, "RESET") in edges
    assert ("top.g.u.valid_i", q, "ENABLE") in edges
    assert (q, q, "SEQUENTIAL") in edges
    assert any(e["source"] == "top.d" and e["source_select"]["left"] == "3" for e in graph.edges)
    assert any(e["source"] == "top.d" for e in graph.ancestors("top.o"))
    assert any(e["source"] == "top.d" for e in graph.ancestors("top.o[1:0]"))
    assert any(e["source"] == "top.g.u.data_o" for e in graph.ancestors("top.o[1]"))
    path = tmp_path / "graph.json"
    graph.write(path, report)
    assert DependencyGraph.load(path).ancestors("top.o") == graph.ancestors("top.o")
