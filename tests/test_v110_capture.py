"""Real Icarus replay of authored cross-cycle examples and alpha-renamings."""
import json
import re
import shutil
import subprocess

import pytest

from tools.v14r3.engine import parse
from tools.v14r5.brief import bind
from tools.v14r5.packet import packet
from tools.v161.repair import apply_answer
from tools.v110.capture import proposals

FSM = """module unit #(parameter W=4) (
 input clock, reset, request, input signed [2:W+1] payload,
 output reg [W-1:0] observed);
 localparam logic [1:0] OPEN=0, WAITING=1, FIRE=2;
 reg [1:0] phase, next_phase;
 always @(posedge clock or posedge reset) begin
   if (reset) phase <= OPEN;
   else phase <= next_phase;
 end
 always @* begin
   case (phase)
     OPEN: next_phase = request ? WAITING : phase;
     WAITING: next_phase = FIRE;
     FIRE: next_phase = OPEN;
     default: next_phase = OPEN;
   endcase
 end
 always @(posedge clock or posedge reset) begin
   if (reset) observed <= '0;
   else if (phase == FIRE) observed <= {payload[2], payload[3:W+1]};
 end
endmodule
"""

FSM_BENCH = """module tb;
 reg clock=0, reset=0, request=0;
 reg [3:0] payload=0;
 wire [3:0] observed;
 unit dut(clock, reset, request, payload, observed);
 always #5 clock=~clock;
 initial begin
   #1; reset=1;
   #1; $display("OBS 0 %b", observed);
   #1; reset=0; request=1; payload=4'ha;
   #4; request=0; payload=4'h2;
   #10; payload=4'h3;
   #9; $display("OBS 1 %b", observed);
   #1; request=1; payload=4'h5;
   #10; request=0; payload=4'h7;
   #19; $display("OBS 2 %b", observed);
   $finish;
 end
endmodule
"""

STALL = """module unit(input clock, reset, request, capacity, input [3:0] payload,
 output wire [3:0] observed);
 reg epoch;
 always @(posedge clock) begin
   if (reset) epoch <= 1'b0;
   else if (request && capacity) epoch <= ~epoch;
 end
 assign observed = payload;
endmodule
"""

STALL_BENCH = """module tb;
 reg clock=0, reset=1, request=0, capacity=0;
 reg [3:0] payload=0;
 wire [3:0] observed;
 unit dut(clock, reset, request, capacity, payload, observed);
 always #5 clock=~clock;
 initial begin
   #6; $display("OBS 0 %b", observed);
   #3; reset=0; request=1; capacity=1; payload=4'hc;
   #3; $display("OBS 1 %b", observed);
   #4; capacity=0; payload=4'h4;
   #1; $display("OBS 2 %b", observed);
   #9; payload=4'h8;
   #1; $display("OBS 3 %b", observed);
   #1; capacity=1; payload=4'h9;
   #1; $display("OBS 4 %b", observed);
   #8; request=0; payload=4'h7;
   #1; $display("OBS 5 %b", observed);
   $finish;
 end
endmodule
"""


def make_packet(folder, rtl, bench, expected, names):
    rename = lambda s: re.sub(r'\b[A-Za-z_]\w*\b', lambda m: names.get(m[0], m[0]), s)
    case = dict(files=['unit.sv'], top=rename('unit'), observe=rename('observed'), expected=expected)
    (folder / 'case.json').write_text(json.dumps(case))
    (folder / 'unit.sv').write_text(rename(rtl))
    (folder / 'bench.sv').write_text(rename(bench))
    return case


def run_sim(folder, binary, size):
    subprocess.run(['iverilog', '-g2012', '-s', 'tb', '-o', str(binary), 'unit.sv', 'bench.sv'],
                   cwd=folder, check=True, timeout=10, capture_output=True)
    replay = subprocess.run(['vvp', '-N', str(binary)], cwd=folder, check=True, timeout=10,
                            capture_output=True, text=True)
    # Icarus 12 can append a source annotation to the bench's $finish.
    observations = '\n'.join(line for line in replay.stdout.splitlines() if line.startswith('OBS '))
    return parse(observations, size)


@pytest.mark.parametrize('names', [
    {},
    dict(unit='j19', clock='i6', reset='d', request='k7', capacity='b62', payload='q',
         observed='d8', phase='kk1', next_phase='n9', OPEN='A', WAITING='B', FIRE='C',
         epoch='F', W='N', dut='m66'),
    dict(unit='v02', clock='f11', reset='n7', request='x3', capacity='m', payload='aicflow_capture_0',
         observed='o44', phase='p20', next_phase='p3', OPEN='Q9', WAITING='Q18', FIRE='Q2',
         epoch='R', W='P18', dut='w'),
])
@pytest.mark.parametrize('rtl,bench,expected,kind', [
    (FSM, FSM_BENCH, [0, 10, 5], 'capture-held'),
    (STALL, STALL_BENCH, [0, 12, 12, 12, 9, 9], 'capture-bypass'),
])
def test_replays_renamed_packets(tmp_path, names, rtl, bench, expected, kind):
    if not all(shutil.which(exe) for exe in ('iverilog', 'vvp')):
        pytest.skip('Icarus Verilog is required')
    public = tmp_path / 'public'
    public.mkdir()
    case = make_packet(public, rtl, bench, expected, names)
    seal = packet(public)
    values, width = run_sim(public, tmp_path / 'original', len(expected))
    assert values != expected
    trace = dict(values=values, width=width, probes=[{} for _ in values])
    rows = proposals(public, case, trace)
    assert rows and rows == proposals(public, case, trace)
    assert packet(public) == seal
    row = next(r for r in rows if r['kind'] == kind)
    edits = row['edits']
    assert len(edits) == len({(e['file'], e['line']) for e in edits}) == 2
    if kind == 'capture-held':
        assert 'signed [2:' + names.get('W', 'W') + '+1]' in edits[0]['after']
    if names.get('payload') == 'aicflow_capture_0':
        assert 'aicflow_capture_1' in edits[0]['after']
    candidate = tmp_path / 'candidate'
    shutil.copytree(public, candidate)
    apply_answer(candidate, dict(root_cause='synthetic cross-cycle replay', edits=edits))
    bind(candidate, case)
    assert run_sim(candidate, tmp_path / 'fixed', len(expected)) == (expected, width)
    assert packet(public) == seal


@pytest.mark.parametrize('kind', ['another clock', 'shared module', 'shadowed operand'])
def test_refuses_unbound_domains_and_operands(tmp_path, kind):
    rtl, bench = FSM, FSM_BENCH
    if kind == 'another clock':
        rtl = rtl.replace('endmodule', 'reg side_value; always @(negedge request) side_value <= payload[2];\nendmodule')
    elif kind == 'shared module':
        bench = bench.replace('module tb;', 'module wrapper; unit hidden(); endmodule\nmodule tb; wrapper nested();')
    else:
        rtl = rtl.replace("else if (phase == FIRE) observed <= {payload[2], payload[3:W+1]};",
                          "else if (phase == FIRE) begin : scoped\n"
                          "  reg signed [2:W+1] payload;\n"
                          "  observed <= {payload[2], payload[3:W+1]};\n end")
    case = make_packet(tmp_path, rtl, bench, [0, 10, 5], {})
    assert not proposals(tmp_path, case, {'values': [0, 0, 0]})


def test_rejects_both_edges_of_same_pin(tmp_path):
    rtl = STALL.replace('always @(posedge clock)', 'always @(posedge clock or negedge clock)')
    rtl = rtl.replace('if (reset) epoch', 'if (!clock) epoch')
    case = make_packet(tmp_path, rtl, STALL_BENCH, [0], {})
    assert not proposals(tmp_path, case, {'values': [1]})


def test_local_clear_does_not_reset_the_shadow(tmp_path):
    rtl = STALL.replace('reg epoch;', 'reg epoch, other_state;')
    rtl = rtl.replace('assign observed', 'always @(posedge clock) other_state <= capacity;\n assign observed')
    case = make_packet(tmp_path, rtl, STALL_BENCH, [0], {})
    rows = proposals(tmp_path, case, {'values': [1]})
    assert rows and all("aicflow_capture_0 <= '0" not in e['after'] for row in rows for e in row['edits'])


@pytest.mark.parametrize('driver', [
    'assign lane[0] = observed[0];',
    'branch_cell inner(observed[0], lane);',
    "assign lane = {1'b0, capacity}; assign lane = {1'b0, observed[0]};",
])
def test_bypass_rejects_unresolved_combinational_fanin(tmp_path, driver):
    rtl = STALL.replace('reg epoch;', f'reg epoch;\n wire [1:0] lane; wire gate;\n {driver}\n assign gate = lane[0];')
    rtl = rtl.replace('request && capacity', 'request && gate')
    rtl += "module branch_cell(input d, output [1:0] y); assign y={1'b0,d}; endmodule\n"
    case = make_packet(tmp_path, rtl, STALL_BENCH, [0], {})
    rows = proposals(tmp_path, case, {'values': [1]})
    assert all(r['kind'] != 'capture-bypass' for r in rows)
    if driver.count('assign lane') < 2:
        assert rows


def test_bypass_accepts_a_single_whole_net_combinational_driver(tmp_path):
    rtl = STALL.replace('reg epoch;', 'reg epoch;\n wire gate;\n assign gate = capacity;')
    rtl = rtl.replace('request && capacity', 'request && gate')
    case = make_packet(tmp_path, rtl, STALL_BENCH, [0], {})
    rows = proposals(tmp_path, case, {'values': [1]})
    assert any(r['kind'] == 'capture-bypass' for r in rows)
