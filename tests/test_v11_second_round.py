"""Focused regressions for Phase 10–17 public analysis and budget controls."""

import hashlib
import json

import pytest

from runtime.basic_debug import BasicDebug
from runtime.evidence.context_budget import cost
from runtime.hardware.graph_store import DependencyGraph
from runtime.localization.fault_seeds import resolve_signal, select_seeds
from runtime.localization.suspicious_rtl import causal_rank
from runtime.hardware_debug import EvidenceBudgetExceeded


def basic(tmp_path):
    (tmp_path / "source").mkdir()
    files = {
        "failure.log": "UVM_INFO tb.sv(1) @ 1: test [LAUNCH] start transaction\nUVM_ERROR tb.sv(2) @ 2: test [FAIL] mismatch\n",
        "design_spec.md": "The output payload must equal input.\n",
        "source/design.sv": "assign output_data = input_data;\n",
    }
    for name, content in files.items():
        (tmp_path / name).write_text(content)
    (tmp_path / "challenge.json").write_text(
        json.dumps(
            {
                "challenge_id": "fixture",
                "inputs": {
                    name: hashlib.sha256(content.encode()).hexdigest() for name, content in files.items()
                },
            }
        )
    )
    return BasicDebug(tmp_path, {"uvm_time_unit": "ns"})


def test_batch_equivalent_and_exact_budget(tmp_path):
    debug = basic(tmp_path)
    separate = [debug.query({"action": "analyze"}), debug.query({"action": "evidence", "level": "L1"})]
    expected = set(debug.delivered)
    assert debug.total_estimate == sum(cost(reply) for reply in separate)
    debug.init_delivery_state()
    reply = debug.query({"action": "investigate"})
    assert debug.delivered == expected and debug.total_estimate == cost(reply)
    repeated = debug.query({"action": "investigate"})
    items = repeated["replies"][0]["packet"]["items"] + repeated["replies"][1]["items"]
    assert not ({item["id"] for item in items} & expected)
    assert cost(reply) <= reply["budget"]
    before = debug.total_estimate
    original = set(debug.delivered)
    debug.max_total_estimate = before + 100
    with pytest.raises(EvidenceBudgetExceeded):
        debug.query({"action": "investigate"})
    assert debug.total_estimate == before and debug.delivered == original


def test_batch_cannot_bypass_basic_ablation(tmp_path):
    debug = basic(tmp_path)
    with pytest.raises(ValueError, match="unavailable"):
        debug.query(
            {
                "action": "batch",
                "queries": [
                    {"action": "analyze"},
                    {"action": "expand", "method": "get_driver_cone", "args": {"signal": "top.x"}},
                ],
            }
        )
    assert not debug.delivered and debug.total_estimate == 0


def test_exact_reference_dedup_and_query_estimate(tmp_path):
    debug = basic(tmp_path)
    request = {
        "action": "expand",
        "method": "get_rtl_span",
        "args": {"path": "source/design.sv", "start_line": 1, "end_line": 1},
    }
    first = debug.query(request)
    assert first["items"] and not debug.query(request)["items"]
    state = debug.query({"action": "state"})
    assert state["resolved_reference_count"] == 1
    assert debug.query({"action": "estimate", "level": "L0"})["local_reply_upper_bound"] == 2000


def test_public_seed_roles_and_hierarchy():
    graph = DependencyGraph()
    for name, direction in [
        ("top.done", "Out"),
        ("top.u.done", "Out"),
        ("top.u.state", ""),
        ("top.u.read_pending", ""),
        ("top.u.valid", ""),
        ("top.v.state", ""),
    ]:
        graph.nodes[name] = {
            "kind": "PORT" if direction else "SIGNAL",
            "direction": direction,
            "register": not direction,
        }
    graph.edge("top.u.done", "top.done", "PORT")
    graph.edge("top.u.state", "top.u.done", "CONTROL")
    aliases = {"top.u.state": "tb.dut.u.state"}
    assert resolve_signal(graph, aliases, "tb.dut.u.state") == "top.u.state"
    assert resolve_signal(graph, aliases, "state") is None
    failure = {
        "message": "transaction did not finish",
        "tag": "TIMEOUT",
        "start_line": 20,
        "related_signals": ["tb.dut.u.state"],
    }
    seeds = select_seeds(graph, failure, [failure], aliases, ["top.done"], limit=6)
    assert seeds[0]["signal"] == "top.u.state"
    assert any(row["signal"] == "top.u.read_pending" for row in seeds)
    assert len({row["group"] for row in seeds}) >= 2


def test_causal_rank_determinism_and_static_recovery():
    loc = {
        "path": "rtl.sv",
        "start_line": 3,
        "end_line": 3,
        "depth": 1,
        "signals": ["top.q"],
        "kinds": ["CONTROL"],
        "reasons": ["guard"],
        "temporal": True,
        "uncertain": False,
        "observations": 1,
        "arcs": 1,
        "certain_arcs": 1,
        "first_time_fs": 5,
        "last_time_fs": 5,
        "active_writes": 1,
        "holds": 0,
    }
    other = {**loc, "start_line": 7, "end_line": 7, "observations": 0, "temporal": False}
    seeds = [{"signal": "top.q", "group": "symptom", "strength": 0.8, "time_fs": 10}]
    dynamic = [{"locations": [loc]}]
    static = [{"locations": [loc, other]}]
    result = causal_rank(dynamic, seeds, recovery=static)
    assert result == causal_rank(dynamic, seeds, recovery=static)
    assert len(result) == 2 and result[0]["start_line"] == 3 and not result[1]["dynamic_path"]
    assert len(causal_rank(dynamic, seeds, mode="R3", recovery=static)) == 1


def test_dynamic_comb_guard_and_memory_address(tmp_path):
    pytest.importorskip("pyslang")
    pytest.importorskip("vcd")
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl
    from runtime.hardware.signal_dependency import build
    from runtime.localization.temporal_slice import TemporalSlicer
    from runtime.waveform import read_vcd
    from runtime.waveform.clock_mapper import ClockMapper

    (tmp_path / "rtl.sv").write_text(
        """module top(input logic clk,sel,we,idx,input logic a,b,d,output logic y,q);
logic mem [0:1];
always_comb begin if(sel) y=a; else y=b; end
always_ff @(posedge clk) begin if(we) mem[idx]<=d; q<=mem[idx]; end
endmodule
"""
    )
    manifest = CompileManifest.from_vcs(tmp_path, ["vcs", "rtl.sv"], "top", rtl_files=["rtl.sv"])
    driver, comp, report = compile_rtl(tmp_path, manifest)
    assert report["errors"] == 0
    graph = build(comp, driver.sourceManager, tmp_path)
    (tmp_path / "trace.vcd").write_text("""$timescale 1 ns $end
$scope module top $end
$var wire 1 ! clk $end
$var wire 1 @ sel $end
$var wire 1 # we $end
$var wire 1 % idx $end
$var wire 1 ^ a $end
$var wire 1 & b $end
$var wire 1 * d $end
$var wire 1 + y $end
$var wire 1 ? q $end
$upscope $end
$enddefinitions $end
#0
0!
1@
1#
0%
1^
0&
1*
1+
0?
#5
1!
#10
0!
0#
#15
1!
1?
#20
0!
""")
    wave = read_vcd(tmp_path / "trace.vcd")
    clocks = ClockMapper(wave, {"clk": {"signal": "top.clk"}})
    dynamic = TemporalSlicer(graph, wave, clocks)
    cone = dynamic.slice("top.y", 15_000_000)
    assert any(edge["source"][0] == "top.a" for edge in cone["edges"])
    assert not any(edge["source"][0] == "top.b" for edge in cone["edges"])
    static = TemporalSlicer(graph, wave, clocks, dynamic_control=False).slice("top.y", 15_000_000)
    assert any(edge["source"][0] == "top.b" for edge in static["edges"])
    memory = dynamic.slice("top.q", 15_000_000)
    assert any(
        edge["kind"] == "MEMORY_RAW" and edge["source"][0] == "top.mem" for edge in memory["edges"]
    )
    assert any(
        edge["source"][0] == "top.d" and edge["source"][2] == 5_000_000 for edge in memory["edges"]
    )


def test_phase17_gate_and_no_model_on_failed_offline(tmp_path):
    from runtime.phase17 import offline_gate, trial_gate

    rows = [
        {
            "task": f"task{i:02}",
            "methods": {"R5": {"top_5": i <= 3, "reciprocal_rank": 0.5, "relevant_rtl_recall": 0.8}},
            "compression": {"compression_ratio": 0.99},
            "citation_failures": 0,
        }
        for i in range(1, 7)
    ]
    checks = offline_gate({"tasks": rows, "heldout_evaluated": 0})
    assert not checks["top5"] and all(v for k, v in checks.items() if k != "top5")
    assert not trial_gate({}, {})[0]


def test_fifo_occupancy_and_fsm_observation(tmp_path):
    pytest.importorskip("vcd")
    from test_hardware_debug_v11 import write_wave
    from runtime.waveform import read_vcd
    from runtime.waveform.clock_mapper import ClockMapper
    from runtime.waveform.protocol_checker import fifo_occupancy
    from runtime.localization.fault_seeds import observed_fsm_transitions

    path = tmp_path / "fixture.vcd"
    write_wave(path)
    wave = read_vcd(path)
    clocks = ClockMapper(wave, {"clock": {"signal": "top.clk"}})
    # Explicit one-domain contract and known initial occupancy.
    result = fifo_occupancy(
        wave,
        clocks,
        {
            "capacity": 2,
            "initial_occupancy": 0,
            "push": "top.valid",
            "pop": "top.ready",
            "full": "top.ready",
            "empty": "top.slow",
            "write_domain": "clock",
            "read_domain": "clock",
        },
    )
    assert result[0]["occupancy"] == 1 and result[1]["occupancy"] == 2
    assert any(row["type"] == "FIFO_OCCUPANCY_VIOLATION" for row in result)
    g = DependencyGraph()
    g.nodes["top.q"] = {"kind": "SIGNAL", "fsm_candidate": True}
    transitions = observed_fsm_transitions(g, wave, {}, 20_000_000)
    assert transitions[0]["time_fs"] == 15_000_000 and transitions[0]["after"] == "0010"


def test_rank_head_reserves_exact_rtl_under_budget():
    from runtime.evidence.evidence_packet import candidate, packet

    rtl = [
        candidate("RTL", {"rank": i, "citation": {"excerpt": "x" * 150}}, 0.15, identifier=f"rtl{i}")
        for i in range(1, 6)
    ]
    logs = [
        candidate("LOG_CONTEXT", {"message": str(i) * 30}, 1, identifier=f"log{i}") for i in range(50)
    ]
    result = packet(logs + rtl, "L1", budget=3000, ranked_head=True)
    assert any(item["kind"] == "RTL" for item in result["items"])
    assert cost(result) == result["estimated_tokens"] <= 3000


def test_custom_campaign_stops_before_launch_when_reserve_insufficient(tmp_path):
    from runtime.phase9 import run
    from runtime.telemetry import Budget

    root = tmp_path / "no-launch"
    result = run(
        root,
        [{"challenge_id": "fixture", "split": "development"}],
        [],
        tmp_path,
        "model",
        "medium",
        schedule=[("CD", "fixture", ("C", "D"))],
        matched=Budget(100, 5, 1, 10),
        soft_total=1000,
        max_attempts=2,
        reserve_by_task={"fixture": 600},
    )
    assert result == [] and not list(root.glob("attempt-*"))
    summary = json.loads((root / "campaign-summary.json").read_text())
    assert summary["not_started"] == 2 and summary["known_actual_tokens"] == 0
