"""Phase 20 synthetic RTL, path provenance, and independent budget controls."""
import pytest

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl
from runtime.v12.pool import RecoveryBuilder, collect, edge_index, extend, lines


RTL = """module leaf(input logic clk, rst, en, input logic [1:0] data, input logic [1:0] addr, output logic [1:0] q);
logic [1:0] saved;
logic [1:0] mem [0:3];
always_ff @(posedge clk) begin
 if (rst) saved <= 0;
 else if (en) begin
  saved <= data;
  mem[addr] <= saved;
 end
end
always_comb begin
 case (addr)
  0: q = saved;
  default: q = mem[addr];
 endcase
end
endmodule
module top(input logic clk,rst,en,input logic a,b,input logic [1:0] addr,output logic x,y,z,w);
leaf u(clk,rst,en,{a,b},addr,{x,y});
leaf v(clk,rst,en,{b,a},addr,{z,w});
endmodule
"""


@pytest.fixture
def graph(tmp_path):
    (tmp_path / "toy.sv").write_text(RTL)
    config = CompileManifest.from_vcs(tmp_path, ["vcs", "toy.sv"], "top", rtl_files=["toy.sv"])
    driver, comp, report = compile_rtl(tmp_path, config)
    assert report["errors"] == 0
    return RecoveryBuilder(driver.sourceManager, tmp_path).build(comp.getRoot())


def span(line, end=None):
    return {"path": "toy.sv", "start_line": line, "end_line": line if end is None else end}


@pytest.mark.parametrize("family,source,target", [
    ("port", "top.a", "top.u.data"), ("port", "top.b", "top.v.data"),
    ("port", "top.u.q", "top.x"), ("port", "top.v.q", "top.z"),
    ("control", "top.u.rst", "top.u.saved"), ("control", "top.u.en", "top.u.saved"),
    ("control", "top.u.addr", "top.u.q"), ("control", "top.v.addr", "top.v.q"),
    ("latched", "top.u.saved", "top.u.q"), ("latched", "top.v.saved", "top.v.q"),
    ("address", "top.u.addr", "top.u.mem"), ("address", "top.v.addr", "top.v.mem"),
])
def test_ast_categories(graph, family, source, target):
    assert any(e["family"] == family and e["source"] == source and e["target"] == target and e["location"] for e in edge_index(graph))


@pytest.mark.parametrize("seed,unrelated", [("top.u.q", "top.v.saved"), ("top.v.q", "top.u.saved")])
def test_instance_frontier(graph, seed, unrelated):
    slices = [{"nodes": [{"signal": seed, "select": None}], "locations": [], "truncated": True}]
    candidates, _ = collect(graph, slices, [])
    assert candidates
    assert all(p["edge"]["source"] != unrelated and p["edge"]["target"] != unrelated for row in candidates.values() for p in row["proofs"])


def test_exact_port_position(graph):
    recovered = [e for e in graph.edges if e.get("recovered") == "exact_port_concatenation" and e["target"] == "top.u.data"]
    assert {e["source"]: e["target_select"]["left"] for e in recovered} == {"top.a": "1", "top.b": "0"}


def test_bounded_edge_inspection(graph):
    slices = [{"nodes": [{"signal": "top.u.q", "select": None}], "locations": [], "truncated": True}]
    _, count = collect(graph, slices, [], max_edges=1)
    assert count["inspected"] == 1 and count["truncated"]


def test_graph_order_determinism(graph):
    slices = [{"nodes": [{"signal": "top.u.q", "select": None}], "locations": [], "truncated": True}]
    result = collect(graph, slices, [])
    graph.edges.reverse()
    assert result == collect(graph, slices, [])


def test_both_growth_caps_and_original_identity():
    base = [{**span(n), "rank": n, "score": 0} for n in range(1, 11)]
    def proof(n):
        return {"hop": 1, "possible": True, "seeds": {0}, "proofs": [{"edge": {"family": "control", "source": "x", "target": "y", "kind": "CONTROL"}}]}
    candidates = {("toy.sv", 11, 13): proof(11), ("toy.sv", 14, 14): proof(14), ("toy.sv", 15, 15): proof(15), ("toy.sv", 16, 16): proof(16)}
    pool, audit = extend(base, candidates, files={"toy.sv": 30})
    assert pool[:10] == base and len(pool) == 12 and len(lines(pool)) == 12
    assert audit["rejected"]["budget"] == 2
    assert extend(base, candidates, allowed=("port",))[0] == base


def test_invalid_source_rejected():
    base = [{**span(n), "rank": n} for n in range(1, 6)]
    raw = {"hop": 1, "possible": True, "seeds": {0}, "proofs": [{"edge": {"family": "control", "source": "x", "target": "y", "kind": "CONTROL"}}]}
    pool, audit = extend(base, {("toy.sv", 8, 8): raw}, files={"toy.sv": 7})
    assert pool == base and audit["rejected"]["invalid_source"] == 1
