"""Synthetic RTL proofs and fail-closed boundaries for tied patches."""

import json
import shutil

import pytest

from tests.test_v19_repair import design
from tools.v14r5.packet import packet
from tools.v161.repair import apply_answer
from tools.v111.equivalence import certify


def _tie(tmp_path, rtl, replacements, bench=None):
    folder, _ = design(tmp_path / 'public', rtl, bench)
    seal = packet(folder)
    candidates = []
    for index, changes in enumerate(replacements):
        if isinstance(changes, str):
            changes = {2: changes}
        edits = [
            dict(file='unit.sv', line=line, before=rtl.splitlines()[line-1].strip(), after=after)
            for line, after in changes.items()
        ]
        dest = tmp_path / f'patch-{index}'
        shutil.copytree(folder, dest)
        tree = apply_answer(dest, dict(root_cause='Synthetic RTL test', edits=edits))
        candidates.append(dict(status='PASS', edits=edits, tree=tree))
    result = certify(folder, candidates)
    assert packet(folder) == seal
    encoded = json.dumps(result)
    assert 'unit.sv' not in encoded and str(tmp_path) not in encoded
    return result, folder, candidates


@pytest.mark.parametrize('signed', ['', 'signed '])
def test_wide_adjacent_relations(tmp_path, signed):
    rtl = f"""module unit(input clk, input {signed}[11:0] state, output reg y);
always @(posedge clk) if (state > 3) y <= 1;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, [
        'always @(posedge clk) if (state <= ((6) + 1)) y <= 1;',
        'always @(posedge clk) if (state < 8) y <= 1;',
        'always @(posedge clk) if (7 >= state) y <= 1;',
    ])
    assert result['status'] == 'PROVED', result
    assert result['proofs'][0]['method'] == 'RELATIONAL_CUTPOINTS'
    assert result['proofs'][0]['evaluations'] < 100


def test_wide_signed_expression_is_distinct(tmp_path):
    rtl = """module unit(input clk, input signed [11:0] a, output reg y);
always @(posedge clk) if (a > 3) y <= 1;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, [
        'always @(posedge clk) if (a <= -1) y <= 1;',
        "always @(posedge clk) if (a <= 12'd4095) y <= 1;",
    ])
    assert result['status'] == 'DISTINCT', result


def test_comparison_does_not_limit_integer_to_signal_width(tmp_path):
    rtl = """module unit(input clk, input [11:0] a, output reg y);
always @(posedge clk) if (a > 3) y <= 1;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, [
        'always @(posedge clk) if (a <= 4095) y <= 1;',
        'always @(posedge clk) if (a < ((4095) + 1)) y <= 1;',
    ])
    assert result['status'] == 'PROVED', result


def test_procedural_truth_and_boolean_forms(tmp_path):
    rtl = """module unit(input clk, input a,b, output reg y);
always @(posedge clk) if (a | b) y <= 1'b1;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, [
        "always @(posedge clk) if (!(~a & ~b)) y <= 1'b1;",
        "always @(posedge clk) if (a || b) y <= 1'b1;",
        "always @(posedge clk) if ((a | b) != 1'b0) y <= 1'b1;",
    ])
    assert result['status'] == 'PROVED', result
    assert result['proofs'][0]['evaluations'] == 16


def test_wide_pointwise_four_state_proof(tmp_path):
    rtl = """module unit(input [31:0] a,b, output [31:0] y);
assign y = a ^ b;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, [
        'assign y = ~a & ~b;',
        'assign y = ~(a | b);',
    ])
    assert result['status'] == 'PROVED', result
    assert result['proofs'][0]['method'] == 'COMPLETE_POINTWISE_DOMAIN'


def test_distinguish_x_and_z_in_assignment(tmp_path):
    rtl = """module unit(input a, output y);
assign y = !a;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, ['assign y = a;', 'assign y = a & 1\'b1;'])
    assert result['status'] == 'DISTINCT', result


def test_two_state_assignment_flattens_x_and_z(tmp_path):
    rtl = """module unit(input logic a, output bit y);
assign y = !a;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, ['assign y = a;', 'assign y = a & 1\'b1;'])
    assert result['status'] == 'PROVED', result


def test_whole_transaction_proved(tmp_path):
    rtl = """module unit(input a,b, output y,z);
assign y = a | b;
assign z = a & b;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, [
        {2: 'assign y = a & b;', 3: 'assign z = a | b;'},
        {2: 'assign y = b & a;', 3: 'assign z = b | a;'},
    ])
    assert result['status'] == 'PROVED', result
    assert result['sites'] == 2


@pytest.mark.parametrize('rtl, line, alternatives, bench, reason', [
    ("""module unit(input a,b, output y);
assign y = a | b;
assign y = a & b;
endmodule""", 2, ['assign y = a ^ b;', 'assign y = b ^ a;'], None, 'MULTIPLE_DRIVERS'),
    ("""module unit #(parameter W=4)(input [W-1:0] a, output [W-1:0] y);
assign y = a;
endmodule""", 2, ["assign y = a ^ '0;", "assign y = '0 ^ a;"], None, 'PARAMETERIZED_CONTEXT'),
    ("""module unit(input a, output y);
assign y = !a;
endmodule""", 2, ['assign y = !(!a);', 'assign y = ~(~a);'],
     'module wrapper; unit other(); endmodule module tb; unit dut(); wrapper w(); endmodule',
     'MULTIPLE_INSTANCES'),
    ("""module unit(input a,b, output y);
assign y = a | b;
function automatic logic copy(input logic a); return a; endfunction
endmodule""", 2, ['assign y = a & b;', 'assign y = copy(a & b);'], None,
     'UNSUPPORTED_EXPRESSION'),
    ("""module unit(input a,b, output reg y);
always @(a) if (a | b) y = 1;
endmodule""", 2, ['always @(a) if (a & b) y = 1;', 'always @(b) if (b & a) y = 1;'],
     None, 'UNBOUND_SITE'),
])
def test_decline_ambiguous_or_unsafe_contexts(tmp_path, rtl, line, alternatives, bench, reason):
    result, _, _ = _tie(tmp_path, rtl, [{line: text} for text in alternatives], bench)
    assert result['status'] == 'UNKNOWN', result
    assert result['reason'] == reason, result


def test_open_candidate_or_tree_drift_is_rejected(tmp_path):
    rtl = """module unit(input a,b, output y);
assign y = a | b;
endmodule"""
    _, folder, candidates = _tie(tmp_path, rtl, ['assign y = a & b;', 'assign y = b & a;'])
    candidates[1]['tree'] = '0' * 64
    assert certify(folder, candidates)['reason'] == 'TREE_MISMATCH'
    candidates[1]['status'] = 'FAIL'
    assert certify(folder, candidates)['reason'] == 'INVALID_CANDIDATES'


def test_wide_guard_with_immutable_localparam(tmp_path):
    rtl = """module unit(input clk, input logic signed [79:0] a, output reg y);
localparam K = 7;
always @(posedge clk) if (a > 3) y <= 1;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, [
        {3: 'always @(posedge clk) if (a <= K) y <= 1;'},
        {3: 'always @(posedge clk) if (a < ((K) + 1)) y <= 1;'},
    ])
    assert result['status'] == 'PROVED', result


def test_procedural_guard_filters_x_and_z_without_changing_branch(tmp_path):
    rtl = """module unit(input clk,a, output reg y);
always @(posedge clk) if (!a) y <= 1;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, [
        'always @(posedge clk) if (a) y <= 1;',
        'always @(posedge clk) if (!(!a)) y <= 1;',
    ])
    assert result['status'] == 'PROVED', result
    assert result['proofs'][0]['evaluations'] == 4


def test_third_candidate_distinguishable_on_unknown_input(tmp_path):
    rtl = """module unit(input a,b, output y);
assign y = a ^ b;
endmodule"""
    result, _, _ = _tie(tmp_path, rtl, [
        'assign y = a | b;',
        'assign y = b | a;',
        "assign y = (a === 1'b1) || (b === 1'b1);",
    ])
    assert result['status'] == 'DISTINCT', result
    assert result['candidates'] == 3
