import json
from pathlib import Path

import pytest

from tools.v14r5.brief import bind
from tools.v14r5.packet import packet
from tools.v14r6.observe import record
from tools.v161 import edits, assist


def packet_for(root, operand='x', op='-', rtl=None):
    root.mkdir()
    rtl=rtl or f"""module test(input [3:0] {operand},output [3:0] z);
// This comment mentions z = x + 7
assign z = {operand} {op} 4'd1;
endmodule
"""
    (root/'unit.v').write_text(rtl)
    (root/'case.json').write_text(json.dumps(dict(files=['unit.v'],top='test',observe='z',expected=[2,3,4,5])))
    (root/'bench.sv').write_text("""module tb;
reg [3:0] q;
integer i;
wire [3:0] result;
test dut(q,result);
initial for (i=0;i<4;i=i+1) begin
   q=i+1; #1; $display("OBS %0d %b",i,result);
end
endmodule
""")
    return root


def test_ast_proposals_are_dut_only_and_exact(tmp_path):
    p=packet_for(tmp_path/'example')
    rows=edits.alternatives(p,edits.read(p/'case.json'))
    assert rows and {c['edit']['file'] for c in rows}=={'unit.v'}
    assert {c['edit']['line'] for c in rows}=={3}
    assert {c['edit']['after'] for c in rows}=={"assign z = x + 4'd1;","assign z = x - 4'd2;","assign z = x - 4'd0;"}


def test_checker_and_macro_are_not_mutated(tmp_path):
    p=packet_for(tmp_path/'example',rtl="""`define DELTA(p) p + 4'd1
module test(input [3:0] x,output [3:0] z);
assign z = `DELTA(x);
endmodule
""")
    assert edits.alternatives(p,edits.read(p/'case.json'))==[]


@pytest.mark.parametrize('raw,changes',[("1'b0",["1'b1"]),("4'hf",["4'he"]),('0',['1']),("4'bzz",[])])
def test_constants(raw,changes):
    assert list(edits.constants(raw))==changes


def test_repeated_evidence_only():
    case=dict(expected=[0,1,2])
    assert assist.signature(case,dict(values=[1,1,2]))==''
    assert 'XOR 1' in assist.signature(case,dict(values=[1,0,3]))
    assert 'preceding' in assist.signature(case,dict(values=[0,0,1]))


def test_candidate_order_and_source_seal(tmp_path):
    picked=[]
    for name in ('x','arbitrary'):
        p=packet_for(tmp_path/name,operand=name)
        before=packet(p)
        trace=record(p)
        pool,orders=edits.portfolios(p,trace)
        picked.append(orders)
        assert all(len(ids)<=edits.CAP for ids in orders.values())
        report=assist.search(p,trace)
        assert report['choices']['guided']['status']=='UNIQUE'
        assert packet(p)==before
        (p/'unit.v').write_text((p/'unit.v').read_text()+'\n')
        with pytest.raises(ValueError):
            edits.portfolios(p,trace)
    assert picked[0]==picked[1]


def test_no_changes_when_passing(tmp_path):
    p=packet_for(tmp_path/'nomismatch',op='+')
    trace=record(p)
    r=assist.search(p,trace)
    assert r['simulations']==0 and r['choices']['guided']['status']=='UNKNOWN'
