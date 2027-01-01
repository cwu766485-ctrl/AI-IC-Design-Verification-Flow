"""Independent RTL and sampled-contract fixtures for all eight checker families."""

import pytest

from runtime.hardware_checkers import Status, admission
from runtime.hardware_checkers.sampled import fifo, fsm, ordered_transfers, ready_valid, reset
from runtime.hardware_checkers.static import compare_ports, inspect, parameter_sweep, static_findings


def elaborate(path, rtl, **kwargs):
    pytest.importorskip("pyslang")
    path.mkdir(exist_ok=True)
    (path / "dut.sv").write_text(rtl + "\n")
    return inspect(path, "dut", ["dut.sv"], **kwargs)


@pytest.mark.parametrize(("ports", "decision"), [
    ("input logic a, output logic b", "RETAIN"),
    ("output logic a, output logic b", "REJECT"),
    ("input logic [1:0] a, output logic b", "REJECT"),
    ("input logic a, output logic b, input logic x", "REJECT"),
    ("input wire a, output wire b", "RETAIN"),
    ("input logic signed a, output logic b", "REJECT"),
], ids=["same", "direction", "width", "added-port", "net-representation", "signed"])
def test_interface(tmp_path, ports, decision):
    before = elaborate(tmp_path / "before", "module dut(input logic a, output logic b); endmodule")
    after = elaborate(tmp_path / "after", f"module dut({ports}); endmodule")
    assert admission(compare_ports(before, after)) == decision


@pytest.mark.parametrize(("ports", "expression", "expected"), [
    ("input logic [3:0] a, output logic [3:0] b", "a", None),
    ("input logic [7:0] a, output logic [3:0] b", "a", "WidthTruncate"),
    ("input logic [3:0] a, output logic [7:0] b", "a", "WidthExpand"),
    ("input logic signed [7:0] a, output logic [7:0] b", "a", "SignConversion"),
    ("input logic [7:0] a, output logic [3:0] b", "a[3:0]", None),
    ("input logic signed a, output logic signed b", "a", None),
], ids=["equal", "truncation", "extension", "signedness", "explicit-slice", "one-bit"])
def test_width(tmp_path, ports, expression, expected):
    result = elaborate(tmp_path, f"module dut({ports}); assign b={expression}; endmodule")
    selected = [finding for finding in static_findings(result) if finding.status == Status.STATIC_WARNING
                and finding.rule_id.startswith("WIDTH.")]
    assert [finding.evidence["code"] for finding in selected] == (
        [f"DiagCode({expected})"] if expected else [])
    assert admission(selected) != "REJECT"


@pytest.mark.parametrize(("logic", "expected"), [
    ("assign b = a;", None),
    ("always_comb if (en) b = a;", "InferredLatch"),
    ("assign b = a; assign b = en;", "MultipleContAssigns"),
    ("logic c; assign b = c | a; assign c = ~b;", "cycle"),
    ("always_comb begin b = 0; if (en) b = a; end", None),
    ("always_ff @(posedge en) b <= b ^ a;", None),
], ids=["direct", "latch", "drivers", "cycle", "default", "sequential-feedback"])
def test_combinational(tmp_path, logic, expected):
    result = elaborate(tmp_path, f"module dut(input logic a,en,output logic b); {logic} endmodule")
    findings = [finding for finding in static_findings(result) if finding.rule_id.startswith("COMBINATIONAL.")
                and finding.status == Status.STATIC_WARNING]
    assert [f.evidence.get("code", "cycle") for f in findings] == (
        [f"DiagCode({expected})" if expected != "cycle" else expected] if expected else [])
    assert admission(findings) != "REJECT"


@pytest.mark.parametrize(("width", "index", "expected"), [
    (4, "W-1", False), (3, "3", True), (1, "0", False),
    (2, "W", True), (16, "W-1", False), (1, "W-1", False),
], ids=["parametric-msb", "hard-coded-oob", "single-bit", "off-by-one", "wide", "single-bit-msb"])
def test_parameterization(tmp_path, width, index, expected):
    rtl = ("module dut #(parameter int W=8)(input logic [W-1:0] a, output logic b);"
           f" assign b=a[{index}]; endmodule")
    profile = {"W": str(width)}
    check = lambda params: elaborate(tmp_path, rtl, parameters=params)
    result = check(profile)
    assert result["ports"]["a"]["width"] == width
    warnings = [f for f in static_findings(result) if f.rule_id == "PARAMETERIZATION.SLANG"]
    assert bool(warnings) == expected
    assert parameter_sweep(check, [profile])[0].evidence["parameters"] == profile


def samples(fields, vectors):
    return [{"cycle": index, **dict(zip(fields, values))} for index, values in enumerate(vectors, 1)]


@pytest.mark.parametrize(("vectors", "expected", "coverage"), [
    ([(0, 1, 0, 15), (0, 1, 1, 15)], False, 1),
    ([(0, 1, 0, 15), (0, 1, 1, 14)], True, 1),
    ([(0, 1, 0, 15), (0, 0, 0, 15)], True, 1),
    ([(0, 1, 0, 15), (1, 0, 0, 1)], False, 0),
    ([(0, 1, 0, None), (0, 1, 1, 1)], False, 0),
    ([(0, 1, 0, 255), (0, 1, 0, 255), (0, 1, 1, 255)], False, 2),
], ids=["accept", "payload-change", "withdrawal", "flush", "unknown", "extended-stall"])
def test_ready_valid(vectors, expected, coverage):
    rows = samples(("reset", "valid", "ready", "data"), vectors)
    finding = ready_valid(rows, payload=["data"])
    check_sample(finding, expected, coverage)


@pytest.mark.parametrize(("depth", "vectors", "expected"), [
    (2, [(0, 1, 0, 0, 0, 1), (0, 0, 0, 1, 0, 0)], False),
    (2, [(0, 1, 0, 2, 1, 0)], True),
    (2, [(0, 0, 1, 0, 0, 1)], True),
    (1, [(0, 1, 1, 1, 1, 0), (0, 1, 1, 1, 1, 0)], False),
    (4, [(0, 1, 0, 0, 0, 1), (0, 0, 0, 0, 0, 1)], True),
    (1, [(0, 1, 1, 0, 0, 1), (0, 0, 0, 0, 0, 1)], False),
], ids=["push", "overflow", "underflow", "full-exchange", "lost-credit", "empty-bypass"])
def test_fifo(depth, vectors, expected):
    rows = samples(("reset", "push", "pop", "occupancy", "full", "empty"), vectors)
    check_sample(fifo(rows, depth=depth), expected, len(rows))


@pytest.mark.parametrize(("vectors", "expected", "coverage"), [
    ([(1, 1, 63), (0, 0, 63)], False, 1),
    ([(1, 1, 4), (0, 1, 4)], True, 1),
    ([(0, 1, 4), (1, 1, 4)], False, 0),
    ([(1, 0, 4095), (1, 0, 4095), (0, 0, 4095)], False, 2),
    ([(1, 1, None), (0, None, None)], False, 0),
    ([(1, 0, 0), (0, 0, 0), (0, 1, 1)], False, 1),
], ids=["clear", "stale-valid", "no-following-edge", "held-reset", "unknown-valid", "new-transaction"])
def test_reset(vectors, expected, coverage):
    rows = samples(("reset", "valid", "data"), vectors)
    check_sample(reset(rows, cleared={"valid": 0}), expected, coverage)


@pytest.mark.parametrize(("vectors", "expected", "coverage"), [
    ([(0, 0, 1), (0, 1, 0)], False, 3),
    ([(0, 0, 1), (0, 0, 0)], True, 3),
    ([(0, 3, 0)], True, 1),
    ([(0, 1, 0), (1, 0, 0)], False, 1),
    ([(0, 0, None), (0, 1, 0)], False, 2),
    ([(0, 1, 1), (0, 1, 0)], False, 3),
], ids=["advance", "missing-transition", "illegal-state", "reset-exception", "unknown-trigger", "legal-hold"])
def test_fsm(vectors, expected, coverage):
    rows = samples(("reset", "state", "advance"), vectors)
    transitions = {0: {(0,): {0}, (1,): {1}}, 1: {(0,): {0}, (1,): {1}}}
    check_sample(fsm(rows, transitions=transitions, trigger_fields=("advance",)), expected, coverage)


def check_sample(finding, expected, coverage):
    assert finding.status == (Status.SIMULATION_VIOLATION if expected else Status.INCONCLUSIVE)
    assert finding.evidence["checks"] == coverage
    assert admission([finding]) == ("REJECT" if expected else "RETAIN")


def test_fifo_pointer_wrap_and_mismatch():
    fields = ("reset", "push", "pop", "occupancy", "full", "empty", "wr_ptr", "rd_ptr")
    rows = samples(fields, [(0, 1, 1, 2, 1, 0, 1, 1), (0, 0, 0, 2, 1, 0, 0, 0)])
    check_sample(fifo(rows, depth=2, pointers=True), False, 2)
    rows[1]["rd_ptr"] = 1
    check_sample(fifo(rows, depth=2, pointers=True), True, 2)


@pytest.mark.parametrize(("values", "drained", "expected", "coverage"), [
    ([7, 9], True, False, 3),
    ([7, 7, 9], True, True, 4),
    ([7], True, True, 2),
    ([7], False, False, 1),
    ([None, 9], True, False, 0),
], ids=["ordered", "duplicate", "lost", "window-open", "unknown-beat"])
def test_ordered_transfers(values, drained, expected, coverage):
    rows = samples(("reset", "valid", "ready", "data"), [(0, 1, 1, value) for value in values])
    finding = ordered_transfers(rows, expected=[(7,), (9,)], fields=("data",), drained=drained)
    check_sample(finding, expected, coverage)
