import json
from pathlib import Path

import pytest

from runtime.evidence.context_budget import cost, select
from runtime.evidence.evidence_packet import candidate
from runtime.localization.suspicious_rtl import evaluate_ranking, rank


def test_budget_selection_and_delta():
    a = candidate("LOG", {"failure": "mismatch"}, 1, mandatory=True)
    b = candidate("RTL", "line 1", .8, features=["a"])
    c = candidate("RTL", "line 2", .1, features=["a"])
    d = candidate("RTL", "line 3", .5, features=["b"])
    budget = cost([a, b, d]) + 160
    result = select([c, d, b, a], budget)
    assert [row["id"] for row in result["items"]] == [a["id"], b["id"], d["id"]]
    assert result["estimated_tokens"] <= budget
    assert select([a, b, d], budget, already=[a["id"], b["id"], d["id"]])["items"] == []
    with pytest.raises(ValueError, match="mandatory"):
        select([a], 1)


def write_wave(path):
    path.write_text("""$timescale 1 ns $end
$scope module top $end
$var wire 1 ! clk $end
$var wire 1 % slow $end
$var wire 1 & en $end
$var wire 1 ^ valid $end
$var wire 1 * ready $end
$var wire 4 @ d [3:0] $end
$var wire 4 # q [3:0] $end
$var wire 4 ? q_alias [3:0] $end
$var wire 4 + out [3:0] $end
$upscope $end
$enddefinitions $end
#0
0!
0%
1&
1^
0*
b0001 @
b0000 #
b0000 ?
b0000 +
#5
1!
b0001 #
b0001 ?
b0001 +
#6
b0010 @
#10
0!
1%
#15
1!
b0010 #
b0010 ?
b0010 +
#16
0&
b1xz0 @
#20
0!
0%
#25
1!
#30
0!
1%
#35
1!
1*
#40
0!
""")


def test_wave_and_temporal_slice(tmp_path):
    pytest.importorskip("vcd")
    pytest.importorskip("pyslang")
    from runtime.waveform import read_vcd
    from runtime.waveform.clock_mapper import ClockMapper
    from runtime.waveform.protocol_checker import handshake
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl
    from runtime.hardware.signal_dependency import build
    from runtime.localization.temporal_slice import TemporalSlicer

    path = tmp_path / "trace.vcd"
    write_wave(path)
    wave = read_vcd(path)
    ns = 1000000
    assert wave.value("top.d", 20*ns) == "1xz0"
    assert wave.value("top.d[2:1]", 20*ns) == "xz"
    assert wave.value("top.q", 15*ns, before=True) == "0001"
    assert wave.value("top.q", 15*ns) == "0010"
    projected = read_vcd(path, signals=["top.q"], start_fs=17*ns, end_fs=35*ns)
    assert projected.value("top.q", 17*ns) == "0010"
    assert set(projected.signals) == {"top.q"}
    clocks = ClockMapper(wave, {"fast": {"signal": "top.clk"}, "slow": {"signal": "top.slow"}})
    assert clocks.cycle("fast", 35*ns) == 4
    assert clocks.cycle("slow", 35*ns) == 2
    events = handshake(wave, clocks, {"domain": "fast", "valid": "top.valid", "ready": "top.ready",
                                     "payload": ["top.q"]})
    assert any(e["type"] == "STABILITY_VIOLATION" and e["cycle"] == 3 for e in events)
    (tmp_path / "rtl.sv").write_text("""module top(input logic clk,en,input logic [3:0] d,output logic [3:0] out);
logic [3:0] q; always_ff @(posedge clk) if (en) q <= d; assign out=q;
endmodule
""")
    manifest = CompileManifest.from_vcs(tmp_path, ["vcs", "rtl.sv"], "top", rtl_files=["rtl.sv"])
    driver, compilation, report = compile_rtl(tmp_path, manifest)
    assert report["errors"] == 0
    graph = build(compilation, driver.sourceManager, tmp_path)
    result = TemporalSlicer(graph, wave, clocks).slice("top.out", 35*ns)
    assert any(edge["kind"] == "HOLD" and edge["reason"] == "all write conditions inactive" for edge in result["edges"])
    assert any(node["signal"] == "top.d" and node["time_fs"] == 15*ns and node["before"] and node["cycle"] == 1 for node in result["nodes"])
    ranking = rank([result], failure_signals=["top.out"])
    assert ranking and all(0 <= r["score"] <= 1 for r in ranking)
    metrics = evaluate_ranking(ranking, [{"path": "rtl.sv", "start_line": 2, "end_line": 2}], 3)
    assert metrics["top_5"] and metrics["relevant_rtl_recall"] == 1


def test_three_stage_temporal_backtracking_and_bit_mapping(tmp_path):
    pytest.importorskip("vcd")
    pytest.importorskip("pyslang")
    from runtime.waveform import read_vcd
    from runtime.waveform.clock_mapper import ClockMapper
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl
    from runtime.hardware.signal_dependency import build
    from runtime.localization.temporal_slice import TemporalSlicer

    rtl = tmp_path / "pipeline.sv"
    rtl.write_text("""module pipe(input logic clk, input logic d,
output logic [1:0] out);
logic s1,s2,s3;
always_ff @(posedge clk) begin s1<=d; s2<=s1; s3<=s2; end
assign out={s3,s1};
endmodule
""")
    manifest = CompileManifest.from_vcs(tmp_path, ["vcs", "pipeline.sv"], "pipe", rtl_files=["pipeline.sv"])
    driver, compilation, report = compile_rtl(tmp_path, manifest)
    assert report["errors"] == 0
    graph = build(compilation, driver.sourceManager, tmp_path)
    vcd = tmp_path / "pipe.vcd"
    vcd.write_text("""$timescale 1 ns $end
$scope module pipe $end
$var wire 1 ! clk $end
$var wire 1 ( d $end
$var wire 1 ) s1 $end
$var wire 1 * s2 $end
$var wire 1 + s3 $end
$var wire 2 / out [1:0] $end
$var wire 1 x array [0] $end
$var wire 1 y array [1] $end
$upscope $end
$enddefinitions $end
#0
0!
0(
0)
0*
0+
b00 /
0x
1y
#1
1!
#2
0!
"""+ "".join(f"#{i*2-1}\n1!\n#{i*2}\n0!\n" for i in range(2, 101)))
    wave = read_vcd(vcd)
    assert wave.value("pipe.array[0]", 1000000) == "0"
    assert wave.value("pipe.array[1]", 1000000) == "1"
    mapper = ClockMapper(wave, {"clock": {"signal": "pipe.clk"}})
    result = TemporalSlicer(graph, wave, mapper).slice("pipe.out[1]", 199000000)
    observed = {(row["signal"], row["cycle"], row["before"]) for row in result["nodes"]}
    assert ("pipe.s2", 99, True) in observed
    assert ("pipe.s1", 98, True) in observed
    assert ("pipe.d", 97, True) in observed
    assert not any(edge["kind"] == "DATA" and edge["source"][0] == "pipe.s1" and edge["target"][0] == "pipe.out" for edge in result["edges"])


def test_waveform_public_passing_comparison(tmp_path):
    pytest.importorskip("vcd")
    from runtime.waveform import read_vcd
    from runtime.waveform.clock_mapper import ClockMapper
    from runtime.waveform.protocol_checker import compare_sampled
    path = tmp_path / "first.vcd"
    write_wave(path)
    second = tmp_path / "second.vcd"
    second.write_text(path.read_text().replace("b0010 #", "b0011 #"))
    a,b = read_vcd(path),read_vcd(second)
    domains = {"clock":{"signal":"top.clk"}}
    diffs=compare_sampled(a,b,ClockMapper(a,domains),ClockMapper(b,domains),"clock",["top.q"])
    assert diffs[0]["cycle"] == 3
