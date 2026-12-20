"""Synthetic edge cases for explicit role maps and drain evidence."""
import json

import pytest

from runtime.evidence.evidence_packet import rtl_candidates
from runtime.hardware_debug import HardwareDebug
from runtime.localization.obligation_trace import promote
from runtime.phase16 import digest
from runtime.phase16q import query_run
from tools.v12.transfer.witness import verify


MUST = "The unit must drain all reads before completion."
EXCEPTION = MUST[:-1] + " unless cancellation is confirmed."
MAY = "The unit may complete with outstanding reads."
RESET = {"p2": "0"}
ACCEPT = {"p3": "1", "p4": "01"}
RETURN = {"p5": "1", "p6": "01"}
CANCEL = {"p7": "1", "p8": "01"}
DONE = {"p9": "1"}
NAMES = ("reset", "accept", "accept_id", "retire", "retire_id", "cancel", "cancel_id", "complete")


def fixture(root, samples, spec=MUST, cutoff=None, *, procedural=False, nested=False, collision=False):
    rtl = """module unit_a(input logic p1,p2,p3,p5,p7,p10,
  input logic [1:0] p4,p6,p8,
  output logic p9);
  assign p9 = p10;
endmodule
"""
    if procedural:
        rtl = rtl.replace("assign p9", "always_comb p9")
    source = root / "source"
    source.mkdir()
    (source / "dut.sv").write_text(rtl)
    (root / "design_spec.md").write_text(spec)
    cutoff = cutoff if cutoff is not None else 10 * len(samples) - 5
    (root / "failure.log").write_text(f"UVM_ERROR @ {cutoff} ns: env [MISMATCH] completion failure\n")
    names = {f"p{i}": 2 if i in (4, 6, 8) else 1 for i in range(1, 11)}
    lines = ["$timescale 1 ns $end", "$scope module unit_a $end"]
    for name, width in names.items():
        lines.append(f"$var wire {width} {name} {name} $end")
    lines += ["$upscope $end", "$enddefinitions $end"]
    for n, sample in enumerate(samples):
        lines.append(f"#{10*n}")
        row = {"p2": "1", **sample, "p10": sample.get("p9", "0")}
        for name, width in names.items():
            value = row.get(name, "0" * width)
            lines.append(value + name if width == 1 else f"b{value} {name}")
        lines += [f"#{10*n+5}", "1p1"]
    lines.append(f"#{10*len(samples)}")
    if nested:
        lines[1:2] = ["$scope module tb $end", "$scope module dut $end"]
        lines.insert(lines.index("$upscope $end"), "$upscope $end")
    (root / "trace.vcd").write_text("\n".join(lines) + "\n")
    argv = ["vcs", "dut.sv"]
    inputs = {p.relative_to(root).as_posix(): digest(p) for p in root.rglob("*") if p.is_file()}
    (root / "challenge.json").write_text(json.dumps({"inputs": inputs, "commands": [argv]}))
    config = {"compile": {"argv": argv, "top": "unit_a", "rtl_files": ["dut.sv"]},
              "signals": ["unit_a.p9"], "ranking_mode": "R11", "evidence_mode": "E5",
              "waveform": {"path": "trace.vcd", "domains": {"s": {"signal": "unit_a.p1"}}}}
    if nested:
        config["aliases"] = {"unit_a." + n: "tb.dut." + n for n in names}
        config["waveform"]["domains"]["s"]["signal"] = "tb.dut.p1"
        if collision:
            config["aliases"]["unit_a.p10"] = "tb.dut.p1"
    roles = {role: f"unit_a.p{i}" for i, role in enumerate(NAMES, 2)}
    return HardwareDebug(root, config), {"signals": roles, "interface": "read", "domain": "s", "reset_active": "0"}


@pytest.mark.parametrize("spec", [MUST, "All read responses shall return before completion.", EXCEPTION])
def test_complete_with_two_reads_and_one_same_edge_return(tmp_path, spec):
    sample = [RESET, ACCEPT, {**ACCEPT, "p4": "10"}, {**RETURN, **DONE}]
    obj, bindings = fixture(tmp_path, sample, spec)
    result = verify(obj, bindings)
    assert result["status"] == "VIOLATION" and result["promote"]
    proof = result["evidence"]
    assert proof["pending_since_fs"] == {"10": 25_000_000}
    assert proof["trace_time_fs"] == 35_000_000
    assert obj.store.resolve(proof["evidence_id"])["excerpt"].strip() == spec
    assert obj.store.resolve(proof["driver_id"])["excerpt"].strip() == "assign p9 = p10;"
    for record in proof["samples"]:
        assert obj.store.resolve(record["id"])["path"] == "trace.vcd"
        assert record["before"] == (record["role"] != "clock")
    obj.ranking, selected = promote(obj.ranking, result["events"])
    assert selected == [("dut.sv", 4, 4)]
    obj.candidates = [i for i in obj.candidates if i["kind"] != "RTL"] + rtl_candidates(obj.store, obj.ranking)
    assert not any(q["citation_failures"] for q in query_run(obj)["queries"])


@pytest.mark.parametrize(("samples", "spec", "status"), [
    ([RESET, ACCEPT, {**RETURN, **DONE}], MUST, "NO_VIOLATION"),
    ([RESET, ACCEPT, {**CANCEL, **DONE}], EXCEPTION, "NO_VIOLATION"),
    ([RESET, ACCEPT, CANCEL, DONE], MUST, "INSUFFICIENT"),
    ([RESET, ACCEPT, DONE, RESET, DONE], MUST, "NO_VIOLATION"),
    ([RESET, ACCEPT, ACCEPT, DONE], MUST, "INSUFFICIENT"),
    ([RESET, ACCEPT, {**ACCEPT, **RETURN}, DONE], MUST, "INSUFFICIENT"),
    ([RESET, ACCEPT, {**ACCEPT, **DONE, "p4": "10"}], MUST, "INSUFFICIENT"),
    ([RESET, ACCEPT, {"p2": "x"}, DONE], MUST, "INSUFFICIENT"),
    ([RESET, {**ACCEPT, "p4": "x0"}, DONE], MUST, "INSUFFICIENT"),
    ([RESET, ACCEPT, {"p5": "z"}, DONE], MUST, "INSUFFICIENT"),
    ([RESET, ACCEPT, {**RETURN, "p6": "00"}, DONE], MUST, "INSUFFICIENT"),
    ([RESET, ACCEPT, {"p1": "x"}, DONE], MUST, "INSUFFICIENT"),
    ([ACCEPT, DONE], MUST, "INSUFFICIENT"),
    ([RESET, ACCEPT, DONE], MAY, "UNBOUND"),
    ([RESET, ACCEPT, DONE], MUST + " " + MAY, "UNBOUND"),
    ([RESET, ACCEPT, DONE], "Interface other: " + MUST, "UNBOUND"),
    ([RESET, ACCEPT, DONE], MUST[:-1] + " if safe.", "UNBOUND"),
    ([RESET, ACCEPT, DONE], MUST[:-1] + " when the guard is enabled.", "UNBOUND"),
    ([RESET, ACCEPT, DONE], MUST + " Cancellation permits immediate exit.", "UNBOUND"),
])
def test_no_unsupported_promotion(tmp_path, samples, spec, status):
    obj, bindings = fixture(tmp_path, samples, spec)
    report = verify(obj, bindings)
    assert report["status"] == status
    assert not report["promote"] and not report["events"] and not report["spans"]


def test_reuse_after_retirement_is_a_distinct_epoch(tmp_path):
    obj, bindings = fixture(tmp_path, [RESET, ACCEPT, RETURN, ACCEPT, DONE])
    report = verify(obj, bindings)
    assert report["promote"] and report["evidence"]["pending_since_fs"] == {"01": 35_000_000}


def test_failure_cutoff_excludes_future_completion(tmp_path):
    obj, bindings = fixture(tmp_path, [RESET, ACCEPT, DONE], cutoff=22)
    assert verify(obj, bindings)["reason"] == "NO_COMPLETION"


def test_unverified_role_map_is_not_salvaged_by_name(tmp_path):
    obj, bindings = fixture(tmp_path, [RESET, ACCEPT, DONE])
    for changes in ({"domain": "other"}, {"reset_active": None}, {"signals": {}},
                    {"signals": {**bindings["signals"], "accept_id": "unit_a.p6"}},
                    {"signals": {**bindings["signals"], "accept": "unit_a.p4"}},
                    {"signals": {**bindings["signals"], "complete": "other.p9"}}):
        assert verify(obj, {**bindings, **changes})["status"] == "UNBOUND"


@pytest.mark.parametrize("procedural", [True, False])
def test_witness_does_not_invent_or_widen_driver(tmp_path, procedural):
    obj, bindings = fixture(tmp_path, [RESET, ACCEPT, DONE], procedural=procedural)
    if not procedural:
        obj.ranking = []
    report = verify(obj, bindings)
    assert report["status"] == "VIOLATION"
    assert not report["promote"] and report["spans"] == []


@pytest.mark.parametrize("collision", [False, True])
def test_trace_clock_requires_unique_inverse_mapping(tmp_path, collision):
    obj, bindings = fixture(tmp_path, [RESET, ACCEPT, DONE], nested=True, collision=collision)
    report = verify(obj, bindings)
    if collision:
        assert report["status"] == "UNBOUND" and not report["promote"]
    else:
        assert report["promote"]
        clocks = [s for s in report["evidence"]["samples"] if s["role"] == "clock"]
        assert len(clocks) == 3 and all(s["signal"] == "tb.dut.p1" for s in clocks)


def test_extra_top_level_port_driver_refuses_citation(tmp_path):
    obj, bindings = fixture(tmp_path, [RESET, ACCEPT, DONE])
    obj.graph.edge("unit_a.other.q", "unit_a.p9", "PORT")
    report = verify(obj, bindings)
    assert report["status"] == "VIOLATION" and not report["promote"]


def test_verified_cancellation_only_retires_its_bound_id(tmp_path):
    obj, bindings = fixture(tmp_path, [RESET, ACCEPT, {**ACCEPT, "p4": "10"}, CANCEL, DONE], EXCEPTION)
    report = verify(obj, bindings)
    assert report["promote"] and report["evidence"]["pending_since_fs"] == {"10": 25_000_000}
