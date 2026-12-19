"""Check the efficient adapter against the frozen graph implementation."""
import json

import pytest

from runtime.hardware.graph_cache import cache_key, load_or_build as original
from tools.efficient.fast_graph import load_or_build


@pytest.fixture
def design(tmp_path):
    pytest.importorskip("pyslang")
    root = tmp_path / "src"
    root.mkdir()
    (root / "defs.inc").write_text("`define SAMPLE(d) d\n")
    (root / "top.sv").write_text("""
`include "defs.inc"
module cell1(input logic clk, rst, en, d, output logic q);
  always_ff @(posedge clk)
    if (rst) q <= 0;
    else if (en) q <= `SAMPLE(d);
endmodule
module top(input logic clk, rst, en, input logic [3:0] d, output logic [3:0] q);
  for (genvar i = 0; i < 4; ++i) begin: stages
    cell1 inst(.clk(clk), .rst(rst), .en(en), .d(d[i]), .q(q[i]));
  end
endmodule
""")
    return root, dict(argv=["vcs", "top.sv"], top="top", rtl_files=["top.sv"])


def test_cross_load_and_identical_cache_bytes(design, tmp_path):
    root, cfg = design
    ref, fast = tmp_path / "ref", tmp_path / "fast"
    old, old_report, old_hit = original(root, cfg, ref)
    new, new_report, new_hit = load_or_build(root, cfg, fast)
    assert not old_hit and not new_hit and old_report == new_report
    assert vars(old) == vars(new)
    key, _ = cache_key(root, cfg)
    assert (ref / f"{key}.json").read_bytes() == (fast / f"{key}.json").read_bytes()
    a, r1, hit1 = load_or_build(root, cfg, ref)
    b, r2, hit2 = original(root, cfg, fast)
    assert hit1 and hit2 and r1 == r2 == old_report
    assert (a.nodes, a.constructs, a.edges) == (b.nodes, b.constructs, b.edges)
    assert a.ancestors("top.q") == b.ancestors("top.q")
    assert not hasattr(a, "_edge_keys")
    a.edge(**a.edges[0])
    assert a.edges == b.edges and a._keys == b._keys
    a.edge("x", "y", "DATA")
    assert len(a.edges) == len(b.edges) + 1


def test_graph_cache_source_and_payload_integrity(design, tmp_path):
    root, cfg = design
    cache = tmp_path / "cache"
    load_or_build(root, cfg, cache)
    (root / "defs.inc").write_text("`define SAMPLE(d) ~d\n")
    assert load_or_build(root, cfg, cache)[2] is False
    path = cache / (cache_key(root, cfg)[0] + ".json")
    data = json.loads(path.read_text())
    data["graph"]["edges"].pop()
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="integrity"):
        load_or_build(root, cfg, cache)
    path.unlink()
    path.symlink_to(root / "top.sv")
    with pytest.raises(ValueError, match="symlink"):
        load_or_build(root, cfg, cache)
    cache.chmod(0o777)
    with pytest.raises(ValueError, match="untrusted"):
        load_or_build(root, cfg, cache)
