"""Third-round synthetic RTL and deterministic evidence/ranking contracts."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.evidence.context_budget import cost
from runtime.evidence.evidence_packet import candidate, packet
from runtime.localization.advanced_ranking import (
    independent_groups,
    fuse,
    hierarchical,
    anomaly_rows,
    key,
)
from runtime.waveform.anomaly import check_contract
from runtime.waveform.protocol_checker import fifo, pipeline, handshake


class Samples:
    """Explicit sampled witnesses for the synthetic RTL below (no simulator claim)."""

    def __init__(self, values):
        self.values = values

    def value(self, signal, time, before=True):
        return self.values.get(signal, {}).get(time)


@pytest.fixture(scope="module")
def synthetic_graph(tmp_path_factory):
    pytest.importorskip("pyslang")
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl
    from runtime.hardware.signal_dependency import build

    root = tmp_path_factory.mktemp("third-round-rtl")
    (root / "synthetic.sv").write_text(
        """module synthetic(input logic clk, rst, en, valid, ready, push, pop, full, empty,
  input logic we, re, wa, ra, input logic [3:0] wd,
  output logic [3:0] counter, missing, incorrect, reset_q, rd,
  output logic [1:0] state, output logic delay_q);
  logic [3:0] mem [0:1];
  always_ff @(posedge clk) begin
    counter <= counter + 2;
    if (en) missing <= missing;
    if (!en) incorrect <= incorrect + 1;
    if (rst) reset_q <= 4'hf;
    state <= 2'b11;
    delay_q <= 1'b0;
    if (we) mem[wa] <= wd;
    if (re) rd <= mem[ra] ^ 4'h1;
  end
endmodule
"""
    )
    manifest = CompileManifest.from_vcs(
        root, ["vcs", "synthetic.sv"], "synthetic", rtl_files=["synthetic.sv"]
    )
    driver, comp, report = compile_rtl(root, manifest)
    assert report["errors"] == 0
    graph = build(comp, driver.sourceManager, root)
    assignments = [row for row in graph.constructs if row["kind"] == "ASSIGNMENT"]
    assert assignments and len({row["process"] for row in assignments}) == 1
    return graph


def witness(**values):
    times = [10, 20, 30, 40]
    wave = Samples({name: dict(zip(times, seq)) for name, seq in values.items()})
    clocks = SimpleNamespace(
        edges={"clk": times}, uncertain={}, cycle=lambda domain, time: times.index(time)
    )
    return wave, clocks


@pytest.mark.parametrize(
    "name,values,contract,expected",
    [
        (
            "counter",
            {"counter": ["0000", "0010", "0100", "0110"]},
            {"kind": "update", "signal": "counter", "delta": 1},
            "UNEXPECTED_UPDATE_VIOLATION",
        ),
        (
            "missing",
            {"missing": ["0000"] * 4, "en": ["1"] * 4},
            {"kind": "update", "signal": "missing", "enable": "en", "delta": 1},
            "MISSING_UPDATE_VIOLATION",
        ),
        (
            "incorrect",
            {"incorrect": ["0000", "0001", "0010", "0011"], "en": ["0"] * 4},
            {"kind": "update", "signal": "incorrect", "enable": "en", "delta": 1},
            "UNEXPECTED_UPDATE_VIOLATION",
        ),
        (
            "reset_q",
            {"reset_q": ["0000", "1111", "1111", "1111"], "rst": ["1"] * 4},
            {
                "kind": "update",
                "signal": "reset_q",
                "reset": "rst",
                "reset_active": "1",
                "reset_value": "0000",
                "delta": 1,
            },
            "RESET_VIOLATION",
        ),
        (
            "state",
            {"state": ["00", "11", "11", "11"]},
            {"kind": "fsm", "signal": "state", "allowed": [["00", "01"], ["01", "10"], ["10", "00"]]},
            "FSM_TRANSITION_VIOLATION",
        ),
    ],
)
def test_synthetic_register_counter_fsm(synthetic_graph, name, values, contract, expected):
    assert "synthetic." + name in synthetic_graph.nodes
    wave, clocks = witness(**values)
    events = check_contract(wave, clocks, {"domain": "clk", **contract})
    assert events and events[0]["type"] == expected


def test_synthetic_fifo_overflow_underflow(synthetic_graph):
    assert "synthetic.push" in synthetic_graph.nodes and "synthetic.pop" in synthetic_graph.nodes
    wave, clocks = witness(push=["1"] * 4, pop=["1"] * 4, full=["1"] * 4, empty=["1"] * 4)
    events = fifo(
        wave,
        clocks,
        {
            "push": "push",
            "pop": "pop",
            "full": "full",
            "empty": "empty",
            "write_domain": "clk",
            "read_domain": "clk",
        },
    )
    assert {e["type"] for e in events} == {"FIFO_OVERFLOW_VIOLATION", "FIFO_UNDERFLOW_VIOLATION"}


def test_synthetic_ready_valid_deadlock_requires_bound(synthetic_graph):
    assert "synthetic.valid" in synthetic_graph.nodes
    wave, clocks = witness(valid=["1"] * 4, ready=["0"] * 4)
    ordinary = handshake(wave, clocks, {"domain": "clk", "valid": "valid", "ready": "ready"})
    assert {e["type"] for e in ordinary} == {"STALL"}
    events = check_contract(
        wave,
        clocks,
        {"kind": "stall", "domain": "clk", "request": "valid", "done": "ready", "max_cycles": 2},
    )
    assert events[0]["type"] == "STALL_BOUND_VIOLATION"


def test_synthetic_pipeline_misalignment(synthetic_graph):
    assert "synthetic.delay_q" in synthetic_graph.nodes
    wave, clocks = witness(valid=["1", "0", "1", "0"], delay_q=["0"] * 4)
    events = pipeline(
        wave, clocks, {"domain": "clk", "input_valid": "valid", "output_valid": "delay_q", "latency": 1}
    )
    assert any(e["type"] == "PIPELINE_LATENCY_VIOLATION" for e in events)


def memory_contract():
    return {
        "kind": "memory_raw",
        "domain": "clk",
        "write_enable": "we",
        "read_enable": "re",
        "write_address": "wa",
        "read_address": "ra",
        "write_data": "wd",
        "read_data": "rd",
        "latency": 1,
    }


def test_synthetic_memory_raw_and_cdc(synthetic_graph):
    assert "synthetic.mem" in synthetic_graph.nodes
    wave, clocks = witness(
        we=["1", "0", "0", "0"],
        re=["0", "1", "0", "0"],
        wa=["0"] * 4,
        ra=["0"] * 4,
        wd=["1000"] * 4,
        rd=["0000", "0000", "1001", "1001"],
    )
    events = check_contract(wave, clocks, memory_contract())
    assert events and events[0]["type"] == "MEMORY_RAW_VIOLATION"
    assert check_contract(wave, clocks, {**memory_contract(), "read_domain": "other"}) == []
    clocks.uncertain = {"clk": [20]}
    assert check_contract(wave, clocks, memory_contract()) == []


def ranked_row(i, score=1):
    return {
        "path": "fixture.sv",
        "start_line": i,
        "end_line": i,
        "score": score,
        "signals": ["top.x"],
        "rank": i,
        "features": {"distance": 0.5, "confidence": 0.5, "control": 0.5, "seed": 0.8},
        "seed_indices": [0],
        "first_observed_time_fs": 10,
        "reasons": [],
    }


def test_redundant_seed_groups_and_fusion_identity():
    rows = [ranked_row(i) for i in range(1, 5)]
    pool = {key(r): r for r in rows}
    assert independent_groups(
        [{"locations": rows}, {"locations": rows}, {"locations": [ranked_row(9)]}]
    ) == [0, 0, 2]
    fused = fuse(pool, [rows, rows[::-1]])
    assert set(map(key, fused)) == set(pool)
    assert fused == fuse(pool, [rows, rows[::-1]])
    assert fused == fuse(pool, [rows, rows[::-1], rows])
    owners = {
        key(row): [{"module": ["top"], "process": 1 if row["rank"] <= 2 else 2, "assignment": key(row)}]
        for row in rows
    }
    reordered = hierarchical(pool, fused, owners)
    assert set(map(key, reordered)) == set(pool) and len(reordered) == len(pool)


def test_no_observed_anomaly_fallback():
    rows = [ranked_row(1, 0.9), ranked_row(2, 0.1)]
    pool = {key(r): r for r in rows}
    out = anomaly_rows(pool, rows, [], [{"locations": []}], [{"signal": "top.x"}])
    assert [r["score"] for r in out] == [0.9, 0.1]
    assert all(r["ranking_features"]["evidence_status"] == "UNKNOWN" for r in out)


def test_evidence_modes_same_budget_and_ids():
    mandatory = candidate(
        "FAILURE", {"message": "observed failure"}, 1, identifier="EVT_1", mandatory=True
    )
    rows = [
        candidate(
            "RTL",
            {
                "citation": {
                    "path": "source/a.sv",
                    "start_line": i,
                    "end_line": i + 1,
                    "excerpt": "x" * 100,
                },
                "rank": i,
                "score": 0.2,
            },
            0.2,
            identifier=f"RTL_{i}",
        )
        for i in range(1, 15)
    ]
    for mode in ["E0", "E1", "E2", "E3", "E4"]:
        result = packet([mandatory, *rows], "L1", budget=1800, ranked_head=True, evidence_mode=mode)
        assert cost(result) == result["estimated_tokens"] <= 1800
        assert "EVT_1" in {i["id"] for i in result["items"]}
        assert len({i["id"] for i in result["items"]}) == len(result["items"])


def test_candidate_gate_explicit_mode_and_original_r5():
    from runtime.phase17 import offline_gate
    from runtime.localization.advanced_ranking import POLICY

    good = {"top_5": True, "reciprocal_rank": 0.5, "relevant_rtl_recall": 0.8}
    bad = {"top_5": False, "reciprocal_rank": 0.1, "relevant_rtl_recall": 0.8}
    tasks = [
        {
            "task": f"task{i:02}",
            "methods": {"R5": good, "R9": bad},
            "compression": {"compression_ratio": 0.99},
            "citation_failures": 0,
        }
        for i in range(1, 7)
    ]
    summary = {"tasks": tasks, "heldout_evaluated": 0, "candidate_policy": POLICY}
    assert all(offline_gate(summary, "R5").values())
    gate = offline_gate(summary)
    assert not gate["top5"] and not gate["mrr"] and gate["recall"]


def test_frozen_rank_tamper_rejected(tmp_path):
    from runtime.phase17 import verify_frozen_files, sha

    p = tmp_path / "rank.json"
    p.write_text("[]")
    seal = {"rank.json": sha(p)}
    verify_frozen_files(tmp_path, seal)
    p.write_text("[1]")
    with pytest.raises(ValueError, match="digest mismatch"):
        verify_frozen_files(tmp_path, seal)


def test_policy_binding_rejects_mismatched_analysis(tmp_path):
    from runtime.phase17 import verify_phase16g, sha
    from runtime.phase16f import code_hashes, canonical_sha
    from runtime.localization.advanced_ranking import POLICY

    names = [f"task{i:02}" for i in range(1, 7)]
    tasks = []
    rows = []
    rank = [{"path": "fixture.sv", "start_line": 1, "end_line": 1}]
    for name in names:
        config = tmp_path / f"{name}-config.json"
        config.write_text("{}")
        tasks.append(
            {
                "challenge_id": name,
                "split": "development",
                "hardware_config": str(config),
                "hardware_config_sha256": sha(config),
                "packet_sha256": "sealed",
            }
        )
        expected = canonical_sha(POLICY)
        raw = {
            "policy": POLICY,
            "analysis_config_sha256": expected,
            "packet_sha256": "sealed",
            "rankings": {"R5": rank, "R9": rank},
        }
        (tmp_path / f"{name}.json").write_text(json.dumps(raw))
        metric = {
            "top_5": False,
            "reciprocal_rank": 0.1,
            "relevant_rtl_recall": 0.8,
            "candidate_pool_size": 1,
        }
        rows.append(
            {
                "task": name,
                "analysis_config_sha256": expected,
                "methods": {"R5": metric, "R9": metric},
                "compression": {"compression_ratio": 0.99},
                "citation_failures": 0,
            }
        )
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(tasks))
    gen = {
        "policy": POLICY,
        "catalog_sha256": sha(catalog),
        "tasks": names,
        "code_hashes": code_hashes(),
        "sha256": {f"{name}.json": sha(tmp_path / f"{name}.json") for name in names},
    }
    generation = tmp_path / "generation-freeze.json"
    generation.write_text(json.dumps(gen))
    summary = {
        "candidate_policy": POLICY,
        "generation_freeze_sha256": sha(generation),
        "tasks": rows,
        "heldout_evaluated": 0,
        "gate": {
            "top5": False,
            "mrr": False,
            "recall": True,
            "log_compression": True,
            "exact_citations": True,
        },
    }
    offline = tmp_path / "summary.json"
    offline.write_text(json.dumps(summary))
    freeze = {
        "sha256": {
            p.name: sha(p) for p in [generation, offline, *[tmp_path / f"{name}.json" for name in names]]
        }
    }
    assert verify_phase16g(catalog, offline, summary, freeze)["runtime_policy"] == POLICY
    summary["tasks"][0]["analysis_config_sha256"] = "tampered"
    with pytest.raises(ValueError, match="configuration mismatch"):
        verify_phase16g(catalog, offline, summary, freeze)
