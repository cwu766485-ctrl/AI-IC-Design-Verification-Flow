"""Synthetic proofs and counterexamples for entire NBA next-state vectors."""

import json
import shutil

import pytest

from tests.test_v19_repair import design
from tools.v14r5.packet import packet
from tools.v161.repair import apply_answer
from tools.v111.transition_proof import certify_transition


def _prove(tmp_path, rtl, first, second):
    folder, _ = design(tmp_path / 'public', rtl)
    original = packet(folder)
    candidates = []
    for index, edits in enumerate((first, second)):
        target = tmp_path / f'copy-{index}'
        shutil.copytree(folder, target)
        rows = [dict(file='unit.sv', line=line, before=rtl.splitlines()[line-1], after=after)
                for line, after in edits.items()]
        tree = apply_answer(target, dict(root_cause='Synthetic NBA proof', edits=rows))
        candidates.append(dict(status='PASS', tree=tree, edits=rows))
    evidence = certify_transition(folder, candidates)
    assert packet(folder) == original
    assert 'unit.sv' not in json.dumps(evidence) and str(folder) not in json.dumps(evidence)
    return evidence, folder, candidates


def test_last_nba_alone_cannot_prove_event_equivalence(tmp_path):
    rtl = """module unit(input clk,e,output reg y);
always @(posedge clk) begin
  if (e) y <= 1'b1;
  if (!e) y <= y;
end
endmodule"""
    result, _, _ = _prove(tmp_path, rtl, {3: "if (e) y <= 1'b0;"},
                           {4: "if (e) y <= 1'b0;"})
    assert result['status'] == 'UNKNOWN' and result['reason'] == 'NBA_SCHEDULE_MISMATCH'
    assert result['proofs'] == [
        dict(method='COMPLETE_FOUR_STATE_NEXT_STATE', evaluations=64, equivalent=True,
             ordered_writes_equal=False)
    ]


def test_nba_sources_use_pre_edge_values(tmp_path):
    rtl = """module unit(input clk, output reg y);
reg q;
always @(posedge clk) begin
  q <= y;
  y <= q;
end
endmodule"""
    result, _, _ = _prove(tmp_path, rtl,
                           {4: 'y <= q;', 5: 'q <= y;'},
                           {4: "q <= (1'b1 ? y : q);", 5: 'y <= (q);'})
    assert result['status'] == 'UNKNOWN' and result['reason'] == 'NBA_SCHEDULE_MISMATCH'
    assert result['proofs'][0]['equivalent']


def test_unknown_procedural_branch_and_mux_differ(tmp_path):
    rtl = """module unit(input clk,e, output reg y);
always @(posedge clk) begin
  if (e) y <= 1'b1;
end
endmodule"""
    result, _, _ = _prove(tmp_path, rtl, {3: "if (e) y <= 1'b0;"},
                           {3: "y <= e ? 1'b0 : y;"})
    assert result['status'] == 'DISTINCT', result
    assert result['proofs'][0]['equivalent'] is False


def test_hidden_state_bit_is_part_of_complete_next_state(tmp_path):
    rtl = """module unit(input clk, output reg y);
reg hidden;
always @(posedge clk) begin
  y <= 1'b1; hidden <= 1'b0;
end
endmodule"""
    result, _, _ = _prove(tmp_path, rtl, {4: "y <= 1'b0; hidden <= 1'bz;"},
                           {4: "y <= 1'b0; hidden <= 1'bx;"})
    assert result['status'] == 'DISTINCT', result


def test_changed_clock_frame_rejected(tmp_path):
    rtl = """module unit(input clk, alt, e, output reg y);
always @(posedge clk) begin
  if (e) y <= 1'b1;
end
endmodule"""
    result, _, _ = _prove(tmp_path, rtl, {3: "if (e) y <= 1'b0;"},
                           {2: 'always @(posedge alt) begin'})
    assert result['status'] == 'UNKNOWN', result
    assert result['reason'] == 'FRAME_MISMATCH', result


@pytest.mark.parametrize('declaration, line, reason', [
    ('reg z = 1;', 'if (e) y <= 0;', 'UNSUPPORTED_DECLARATION'),
    ('always @(negedge clk) y <= 0;', 'if (e) y <= 0;', 'UNSUPPORTED_PROCESS'),
    ('reg [3:0] z;', 'if (e) y <= 0;', 'DOMAIN_BUDGET'),
    ('', 'if (e) y = 0;', 'UNSUPPORTED_STATEMENT'),
    ('', 'if (e) #1 y <= 0;', 'UNSUPPORTED_STATEMENT'),
])
def test_unsupported_frames_and_statements(tmp_path, declaration, line, reason):
    rtl = f"""module unit(input clk,e, output reg y);
{declaration}
always @(posedge clk) begin
  if (e) y <= 1;
end
endmodule"""
    result, _, _ = _prove(tmp_path, rtl, {4: 'if (!e) y <= 0;'}, {4: line})
    assert result['status'] == 'UNKNOWN', result
    assert result['reason'] == reason, result


def test_tampered_tree_rejected(tmp_path):
    rtl = """module unit(input clk, output reg y);
always @(posedge clk) begin
  y <= 1'b0;
end
endmodule"""
    _, folder, candidates = _prove(tmp_path, rtl, {3: "y <= 1'b1;"}, {3: "y <= (1'b1);"})
    candidates[1]['tree'] = '0' * 64
    result = certify_transition(folder, candidates)
    assert result['status'] == 'UNKNOWN', result
    assert result['reason'] == 'TREE_MISMATCH', result


def test_domain_limit_includes_unused_pre_state_and_input(tmp_path):
    rtl = """module unit(input clk,e, output reg y);
reg [2:0] q;
always @(posedge clk) begin
  if (e) y <= 1'b1;
end
endmodule"""
    result, _, _ = _prove(tmp_path, rtl, {4: "if (e) y <= 1'b0;"},
                           {4: "if (e != 1'b0) y <= 1'b0;"})
    assert result['status'] == 'PROVED', result
    assert result['proofs'][0]['evaluations'] == 4096


def test_same_final_level_can_still_trigger_an_edge(tmp_path):
    from tools.v14r5.packet import measure
    rtl = """module unit(input clk,e, output reg y);
always @(posedge clk) begin
  if (!e) y <= 0;
  else begin
    y <= 1;
    ;
  end
end
endmodule"""
    _, _, _ = _prove(tmp_path, rtl, {5:'y <= 0;'}, {6:'y <= 0;'})
    bench = """module tb;
reg clk=0,e=0,saw=0; wire y;
unit dut(clk,e,y);
always @(posedge y) saw=1;
initial begin
 #1; clk=1; #1; clk=0; #1; e=1; #1; clk=1; #1;
 $display("OBS %0d %b",0,{saw,y});
 $finish(0);
end
endmodule
"""
    outputs = []
    for idx in (0,1):
        root = tmp_path / f'copy-{idx}'
        case = dict(top='unit', observe='y', files=['unit.sv'], expected=[0])
        (root/'case.json').write_text(json.dumps(case))
        (root/'bench.sv').write_text(bench)
        outputs.append(measure(root))
    assert outputs == [([0], 2), ([2], 2)]
