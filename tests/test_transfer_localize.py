"""Development fixtures only. No challenge generator or oracle import."""

import pytest

from runtime.hardware_debug import HardwareDebug
from runtime.localization.ranking_forensics import key
from runtime.v12.pool import lines
from tools.v12.transfer.localize import checker_binding, localize, recover, walk
from tools.v12.transfer.packets import static_packet

RTL = """module demo(input logic clk, input logic fire, input logic gate, output logic seen, output logic y);
logic a, b, c, d, e;
assign a = gate;
assign b = a ^ gate;
assign c = b & gate;
assign d = c || gate;
assign e = d & gate;
assign y = e;
always_ff @(posedge clk) begin
  if (fire) seen <= 1'b1;
  else if (gate) seen <= 1'b0;
end
endmodule
"""


def make(root, **kwargs):
    params = dict(rtl=RTL, top="demo", request="fire", wait="seen", seed="y", message="等待超时")
    config = static_packet(root, **{**params, **kwargs})
    return HardwareDebug(root, config)


def test_public_loop_reaches_distinct_cone(tmp_path):
    debug = make(tmp_path)
    base = debug.ranking
    assert checker_binding(debug)[:2] == ("demo.seen", "demo.fire")
    ranking, audit = localize(debug, base)
    assert audit["groups"] and audit["request"] == "demo.fire"
    assert len(base) <= len(ranking) <= len(base) * 6 // 5
    assert len(lines(ranking)) <= len(lines(base)) * 6 // 5
    assert set(map(key, base)) <= set(map(key, ranking))
    assert ranking[0]["start_line"] in (10, 11)
    assert ranking[0]["ranking_features"]["traces"]["static"]["uncertain"]
    assert debug.store.resolve(audit["evidence_id"])["path"] == "source/monitor.sv"


@pytest.mark.parametrize("problem", ["line", "tag", "wave", "unknown", "wrong_direction", "foreign"])
def test_exact_fallback(tmp_path, problem):
    debug = make(tmp_path, wait="fire" if problem == "wrong_direction" else "seen")
    if problem == "line":
        debug.failure = {**debug.failure, "line": 3}
    if problem == "tag":
        debug.failure = {**debug.failure, "tag": "MISMATCH", "message": "timeout counter mismatch"}
    if problem == "wave":
        debug.wave = object()
    if problem == "unknown":
        debug.failure = {**debug.failure, "source": None}
    if problem == "foreign":
        debug.config["compile"]["top"] = "foreign"
    ranking, audit = localize(debug, debug.ranking)
    assert not audit["groups"] and ranking == debug.ranking


def test_graph_budget_and_renaming(tmp_path):
    def inspect(root, rtl, wait):
        debug = make(root, rtl=rtl, wait=wait)
        graph = recover(debug)
        paths, audit = walk(graph, "demo." + wait, forward=False, max_edges=1)
        assert audit["truncated"] and audit["edges"] == 1
        return [key(graph.edges[i]["location"]) for i in paths]
    assert inspect(tmp_path / "a", RTL, "seen") == inspect(tmp_path / "b", RTL.replace("seen", "x77"), "x77")


def test_head_delivery_preserves_exact_source_location(tmp_path):
    from tools.v12.transfer.predict import one

    make(tmp_path)
    results = one(tmp_path)
    row = results["transfer"]
    assert row["audit"]["fallback"]
    assert row["audit"]["groups"][0]["bounds"][1] <= 5
    assert all(not q["citation_failures"] for q in row["replies"])
    assert any(c[0] == "source/unit.sv" and c[1] == row["spans"][0][1]
               for q in row["replies"][:2] for c in q["citations"])


def test_identical_leaf_names_never_bridge_instances(tmp_path):
    rtl = """module leaf(input x, output y);
assign y = !x;
endmodule
module demo(input fire, input spare, output seen, output y);
leaf left(fire, seen);
leaf right(spare, y);
endmodule
"""
    debug = make(tmp_path, rtl=rtl)
    graph = recover(debug)
    paths, _ = walk(graph, "demo.seen", forward=False)
    nodes = {graph.edges[i]["source"] for i in paths}
    assert "demo.fire" in nodes and "demo.spare" not in nodes
    assert all(".right." not in n for n in nodes)


def test_concatenation_selection_rejects_opposite_bit(tmp_path):
    rtl = """module leaf(input [1:0] x, output y);
assign y = x[0];
endmodule
module demo(input fire, input spare, output seen, output y);
leaf cell_a({spare, fire}, seen);
assign y = spare;
endmodule
"""
    debug = make(tmp_path, rtl=rtl)
    graph = recover(debug)
    paths, _ = walk(graph, "demo.seen", forward=False)
    nodes = {graph.edges[i]["source"] for i in paths}
    assert "demo.fire" in nodes and "demo.spare" not in nodes
