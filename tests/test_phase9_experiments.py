import json
from pathlib import Path

import pytest

from runtime.phase9 import gate, reserve, usage
from runtime.phase9_results import measured_output


def test_soft_budget_and_gate():
    a = {"isolation": {"status": "PASS"}, "session_id": "a", "input_tokens": 1_000_000,
         "output_tokens": 50, "tool_calls": 10, "stages": [{"status": "PASS"}]}
    d = {**a, "session_id": "d", "input_tokens": 300_000, "tool_calls": 12,
         "repair_status": "PATCH_SUBMITTED", "submitted_status": "PATCH_SUBMITTED", "artifact_integrity": "PASS"}
    assert usage(a) == 1_000_050
    assert gate(a, d)[0]
    assert not gate(a, {**d, "input_tokens": 1_200_000})[0]
    assert not gate(a, {**d, "submitted_status": "INSUFFICIENT_EVIDENCE"})[0]
    assert usage({**a, "output_tokens": "UNKNOWN"}) is None
    assert reserve([{**a, "challenge_id": "task"}, {**d, "challenge_id": "task"}], "task") == 1_000_050


def test_basic_evidence_ablation_no_hardware(tmp_path):
    from runtime.basic_debug import BasicDebug
    import hashlib
    (tmp_path / "source").mkdir()
    files = {"failure.log": "UVM_INFO tb.sv(1) @ 10: test [LAUNCH] started a transaction\n"
                            "UVM_ERROR tb.sv(2) @ 20: test [ERROR] mismatch\n",
             "design_spec.md": "Maintain the interface contract.\n",
             "source/example.sv": "assign output_data = input_data;\n"}
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    challenge = {"challenge_id": "task", "inputs": {name: hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
                                                        for name in files}}
    (tmp_path / "challenge.json").write_text(json.dumps(challenge))
    debug = BasicDebug(tmp_path, {"uvm_time_unit": "ns"})
    a = debug.query({"action": "analyze"})
    assert not a["waveform_available"] and a["ranked_spans"] == 0
    with pytest.raises(ValueError):
        debug.query({"action": "expand", "method": "get_driver_cone", "args": {"signal": "x"}})
    r = debug.query({"action": "expand", "method": "get_rtl_span",
                     "args": {"path": "source/example.sv", "start_line": 1, "end_line": 1}})
    assert r["items"][0]["content"]["excerpt"] == files["source/example.sv"].strip()


def test_graph_cache_invalidation(tmp_path):
    pytest.importorskip("pyslang")
    from runtime.hardware.graph_cache import cache_key, load_or_build
    root = tmp_path / "public"
    root.mkdir()
    source = root / "test.sv"
    source.write_text("module top(input logic a,output logic y); assign y=a; endmodule\n")
    config = {"argv": ["vcs", "test.sv"], "top": "top", "rtl_files": ["test.sv"]}
    key, _ = cache_key(root, config)
    cache = tmp_path / "cache"
    _, _, hit = load_or_build(root, config, cache)
    assert not hit
    graph, report, hit = load_or_build(root, config, cache)
    assert hit and report["errors"] == 0 and graph.nodes
    source.write_text("module top(input logic a,output logic y); assign y=~a; endmodule\n")
    assert cache_key(root, config)[0] != key
    _, _, hit = load_or_build(root, config, cache)
    assert not hit
    before, _ = cache_key(root, config)
    (root / "defs.inc").write_text("`define ENABLE 1\n")
    assert cache_key(root, config)[0] != before


def test_output_observations_do_not_claim_provider_visibility(tmp_path):
    (tmp_path / "source").mkdir()
    (tmp_path / "failure.log").write_text("failure long sequence data\n")
    (tmp_path / "source/a.sv").write_text("assign meaningful_data = input_data;\n")
    events = [{"type": "item.completed", "item": {"type": "command_execution",
                "aggregated_output": "failure long sequence data\n1:assign meaningful_data = input_data;\n"}}]
    result = measured_output(tmp_path, events, {"patchable_rtl": ["a.sv"]}, tmp_path)
    assert result["exact_log_line_bytes_observed"] > 0
    assert result["unique_rtl_lines_observed"] == 1
    assert result["model_visible_log_bytes"] == "UNKNOWN"


def test_wave_query_lazy_projection_and_missing_signal(tmp_path):
    pytest.importorskip("vcd")
    from runtime.hardware_debug import HardwareDebug
    from runtime.waveform import read_vcd
    from types import SimpleNamespace
    from test_hardware_debug_v11 import write_wave

    path = tmp_path / "trace.vcd"
    write_wave(path)
    debug = HardwareDebug.__new__(HardwareDebug)
    debug.wave = read_vcd(path, signals=["top.q"])
    debug.aliases = {"rtl.q": "top.q", "rtl.data": "top.d"}
    debug.config = {"waveform": {"path": "trace.vcd"}}
    debug.store = SimpleNamespace(public_path=lambda name: path)
    debug.deliver = lambda items, level, *, wave: (items, wave)
    items, wave = debug.waveform_query({"signals": ["rtl.q", "rtl.data", "missing"],
                                       "start_fs": 15_000_000, "end_fs": 20_000_000})
    assert any(item["kind"] == "WAVE_SAMPLE" and item["content"]["signal"] == "top.d" for item in items)
    assert any(item["kind"] == "WAVE_QUERY_STATUS" and item["content"]["unavailable_signals"] == ["missing"] for item in items)
    assert wave.citation("top.d", 16_000_000)
