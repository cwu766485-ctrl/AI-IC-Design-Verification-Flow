"""Clocked, combinational and tap alignment on authored Icarus fixtures."""
import json
import re
import shutil
import subprocess

import pytest

from tools.v14r3.engine import parse
from tools.v14r5.packet import packet
from tools.v161.repair import apply_answer
from tools.v110.align import proposals

HEADER = """module fixture #(parameter W=4) (
 input clock, reset, input signed [2:W+1] payload,
 output reg signed [2:W+1] observed);
"""
CLOCKED = """
always @(posedge clock) begin
 if (reset) observed <= '1;
 else observed <= payload ^ 4'd3;
end
"""
COMB = """
reg state_bit;
always @(posedge clock) begin
 if (reset) state_bit <= 0;
 else state_bit <= ~state_bit;
end
assign observed = payload ^ 4'd3;
"""
EARLY_COMB = """
reg signed [2:W+1] intermediate;
always @(posedge clock) begin
 if (reset) intermediate <= '0;
 else intermediate <= payload ^ 4'd3;
end
assign observed = intermediate;
"""
EARLY_NBA = """
reg signed [2:W+1] intermediate;
always @(posedge clock) begin
 if (reset) begin
   intermediate <= '0;
   observed <= '0;
 end else begin
   intermediate <= payload ^ 4'd3;
   observed <= intermediate;
 end
end
"""
LATE = """
reg signed [2:W+1] intermediate;
always @(posedge clock) begin
 if (reset) intermediate <= '0;
 else intermediate <= payload;
end
always_comb observed = payload;
"""
VALUES = [9, 3, 12, 5, 2, 15, 8, 7]


def _fixture(folder, rtl, values, expected, sampled, names=None):
    names = names or {}

    def rename(text):
        return re.sub(r'\b[A-Za-z_]\w*\b', lambda m: names.get(m[0], m[0]), text)

    rows = '\n'.join(
        f"@(negedge clock); reset=0; payload=4'd{v}; "
        + ('@(posedge clock); ' if sampled else '')
        + f'#1; $display("OBS {i} %b", observed);'
        for i, v in enumerate(values, 1)
    )
    bench = f"""module tb;
reg clock=0, reset=1;
reg [3:0] payload=3;
wire [3:0] observed;
fixture dut(clock, reset, payload, observed);
always #5 clock=~clock;
initial begin
  #6; $display("OBS 0 %b", observed);
  {rows}
  $finish;
end
endmodule
"""
    case = dict(files=['unit.sv'], top=rename('fixture'), observe=rename('observed'), expected=expected)
    (folder / 'case.json').write_text(json.dumps(case))
    (folder / 'bench.sv').write_text(rename(bench))
    (folder / 'unit.sv').write_text(rename(HEADER + rtl + '\nendmodule\n'))
    return case


def _simulate(folder, executable, size):
    if not all(shutil.which(exe) for exe in ('iverilog', 'vvp')):
        pytest.skip('Icarus Verilog is required')
    subprocess.run(['iverilog', '-g2012', '-s', 'tb', '-o', str(executable), 'unit.sv', 'bench.sv'],
                   cwd=folder, check=True, timeout=10, capture_output=True)
    run = subprocess.run(['vvp', '-N', str(executable)], cwd=folder, check=True, timeout=10,
                         capture_output=True, text=True)
    return parse('\n'.join(line for line in run.stdout.splitlines() if line.startswith('OBS ')), size)


@pytest.mark.parametrize('names', [
    {},
    dict(fixture='s91', clock='p', reset='a17', payload='l', observed='c4',
         intermediate='z6', state_bit='y8', W='I', dut='e92'),
    dict(fixture='n0', clock='v44', reset='q7', payload='x4', observed='s',
         intermediate='aicflow_align_0', state_bit='aicflow_align_0', W='C', dut='r1'),
])
@pytest.mark.parametrize('rtl,sampled,expected,kind', [
    (CLOCKED, True, [15, 15, *(n ^ 3 for n in VALUES[:-1])], 'align-delay-nba'),
    (COMB, False, [0, 0, *(n ^ 3 for n in VALUES[:-1])], 'align-delay-comb'),
    (EARLY_COMB, False, [0, *(n ^ 3 for n in VALUES)], 'align-tap-earlier'),
    (EARLY_NBA, True, [0, *(n ^ 3 for n in VALUES)], 'align-tap-earlier'),
    (LATE, False, [0, 0, *VALUES[:-1]], 'align-tap-later'),
])
def test_output_alignment_replays(tmp_path, rtl, sampled, expected, kind, names):
    public = tmp_path / 'public'
    public.mkdir()
    case = _fixture(public, rtl, VALUES, expected, sampled, names)
    seal = packet(public)
    actual, width = _simulate(public, tmp_path / 'before', len(expected))
    assert actual != expected
    trace = dict(values=actual, width=width)
    rows = proposals(public, case, trace)
    assert rows and rows == proposals(public, case, trace)
    candidate = next(r for r in rows if r['kind'] == kind)
    assert candidate['reasons'] and 1 <= len(candidate['edits']) <= 8
    if kind.startswith('align-delay'):
        assert 'signed [2:' + names.get('W', 'W') + '+1]' in candidate['edits'][0]['after']
    repaired = tmp_path / 'repaired'
    shutil.copytree(public, repaired)
    apply_answer(repaired, dict(root_cause='synthetic phase shift', edits=candidate['edits']))
    assert _simulate(repaired, tmp_path / 'after', len(expected)) == (expected, width)
    assert seal == packet(public)


@pytest.mark.parametrize('variant', ['two-clock', 'feedback', 'no-shift', 'periodic', 'partial'])
def test_refuses_unproved_output_shifts(tmp_path, variant):
    rtl = CLOCKED
    actual = [15, *(n ^ 3 for n in VALUES)]
    expected = [15, *actual[:-1]]
    if variant == 'two-clock':
        rtl += 'reg extra; always @(negedge clock) extra <= payload[2];\n'
    elif variant == 'feedback':
        rtl = rtl.replace('payload ^', 'observed ^')
    elif variant == 'no-shift':
        expected = [0] * len(actual)
    elif variant == 'periodic':
        actual, expected = [1, 0] * 4 + [1], [0, 1] * 4 + [0]
    else:
        rtl = rtl.replace('else observed <= payload', 'else observed[2:W+1] <= payload')
    case = _fixture(tmp_path, rtl, VALUES, expected, True)
    assert proposals(tmp_path, case, dict(values=actual, width=4)) == []


def test_computed_register_cannot_mask_a_direct_delay_tap(tmp_path):
    # A computed RHS has no single driving symbol. A later direct stage remains usable.
    other = """
reg signed [2:W+1] computed;
always @(posedge clock) begin
 if (reset) computed <= '0;
 else computed <= payload + 1;
end
"""
    expected = [0, 0, *VALUES[:-1]]
    case = _fixture(tmp_path, other + LATE, VALUES, expected, False)
    rows = proposals(tmp_path, case, dict(values=[3, *VALUES], width=4))
    taps = [r for r in rows if r['kind'] == 'align-tap-later']
    assert len(taps) == 1
    assert 'intermediate' in taps[0]['edits'][0]['after']
    assert 'computed' not in taps[0]['edits'][0]['after']
