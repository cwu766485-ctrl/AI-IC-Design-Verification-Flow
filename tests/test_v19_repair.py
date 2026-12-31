import json
from pathlib import Path

import pytest
from tools.v14r2.isolation import read
from tools.v14r5.packet import packet
from tools.v14r6.observe import record
from tools.v161.check import check_answer
from tools.v18.search import run as previous
from tools.v19 import blocks,bounds,gates,geometry,assist
from tools.v19.source import symbols_preserved
from tools.v19.search import run


def design(path,rtl,bench=None,expected=None):
    path.mkdir()
    (path/'unit.sv').write_text(rtl)
    (path/'bench.sv').write_text(bench or 'module tb; unit dut(); endmodule')
    case=dict(top='unit',observe='y',files=['unit.sv'],expected=expected or [1])
    (path/'case.json').write_text(json.dumps(case))
    return path,case


def kinds(tmp_path,rtl):
    src,c=design(tmp_path/'p',rtl)
    return {row['kind']:row['edits'] for row in blocks.proposals(src,c)}


def test_priority(tmp_path):
    rtl="""module unit(input clk,a,b,output reg y);
always @(posedge clk) begin
    if(a) y <= 1;
    if(b) y <= 0;
end
endmodule"""
    e,=kinds(tmp_path,rtl)['block-priority']
    assert e['line']==4 and e['after']=='else if(b) y <= 0;'


def test_priority_distinct_state(tmp_path):
    rtl="""module unit(input clk,a,b,output reg y,z);
always @(posedge clk) begin
    if(a) y <= 1;
    if(b) z <= 0;
end
endmodule"""
    assert 'block-priority' not in kinds(tmp_path,rtl)


def test_complete_reset(tmp_path):
    rtl="""module unit(input clk,r,a,output reg y,z);
always @(posedge clk) begin
    if(r) begin
        y <= 0;
    end else begin
        y <= a;
        z <= y;
    end
end
endmodule"""
    e,=kinds(tmp_path,rtl)['block-reset']
    assert "z <= '0;" in e['after'] and e['line']==3


def test_branch_transfer(tmp_path):
    rtl="""module unit(input v,a,b, output reg y,z);
always @* if(v) begin
  y=a;
  z=b;
end else begin
  y=b;
  z=a;
end
endmodule"""
    edits=kinds(tmp_path,rtl)['block-branch-transfer']
    assert {e['line'] for e in edits}=={3,4,6,7}


@pytest.mark.parametrize('op', ['<','>>','*'])
def test_sign(tmp_path,op):
    rtl=f"""module unit(input [7:0] a,b,output [7:0] y);
assign y = a {op} b;
endmodule"""
    e,=kinds(tmp_path,rtl)['block-sign']
    assert '$signed(a)' in e['after']
    assert ('>>>' in e['after'])==(op=='>>')


def test_resize_bound_and_preserve(tmp_path):
    rtl="""module unit #(parameter N=5)(input c,b, output y);
reg [N:0] q;
always @(posedge c) q[N:0] <= {q[N-1:0],b};
assign y = q[N];
endmodule"""
    folder,c=design(tmp_path/'public',rtl)
    rows,names=bounds.generate(folder,c)
    assert names=={'unit.sv':{'N'}}
    sizes=[r['edits'] for r in rows if r['kind']=='symbol-resize']
    assert len(sizes)==2 and all(len(r)==3 for r in sizes)
    assert 'q[N-1:0] <= {q[N-2:0]' in sizes[0][1]['after']
    tap=next(r['edits'] for r in rows if r['kind']=='symbol-tap')
    assert symbols_preserved(tap,names)
    assert not symbols_preserved([dict(tap[0],after='assign y = q[4]; // N')],names)


def test_symbolic_comparison(tmp_path):
    src,c=design(tmp_path/'p',"""module unit #(parameter N=4)(input [3:0] a,output y);
assign y = a == N;
endmodule""")
    assert {r['edits'][0]['after'] for r in geometry.proposals(src,c)}=={
        'assign y = a == N-1;', 'assign y = a == N+1;'}


def test_lane_bundle(tmp_path):
    rtl="""module unit(input [15:0] v,d,input [1:0] s,output reg [15:0] y,q,output reg [3:0] m);
always @* begin
    m=4'b1 << s;
    y={12'b0,v[3:0]};
    q=d << s;
end
endmodule"""
    a,b=kinds(tmp_path,rtl)['block-lane-local']
    assert 'v[((s) * 4) +: 4]' in a['after'] and '((s) * 4)' in b['after']


def test_qualifier_public_witness(tmp_path):
    rtl="""module unit(input enable,input [3:0] x,output [3:0] y);
assign y=x;
endmodule"""
    bench="""module tb;
reg [3:0] x;
integer i;
wire [3:0] obs;
reg en;
unit dut(en,x,obs);
initial for(i=0;i<16;i=i+1) begin
  x=i; en=i%2; #1; $display("OBS %0d %b",i,obs);
end
endmodule"""
    folder,c=design(tmp_path/'p',rtl,bench,[i if i%2 else 0 for i in range(16)])
    tr=record(folder)
    row,=gates.proposals(folder,c,tr)
    assert 'enable ?' in row['edits'][0]['after']
    tr['pins'][0]['enable']=None
    assert gates.proposals(folder,c,tr)==[]


def delay(tmp_path,depth):
    return design(tmp_path,"""module unit #(parameter N=4)(input c,b,output y);
reg [N:0] state=0;
always @(posedge c) state[N:0] <= {state[N-1:0],b};
assign y = state[N];
endmodule""",f"""module tb;
reg c=0,b;
integer i;
wire obs;
unit #(.N({depth})) dut(c,b,obs);
initial for(i=0;i<18;i=i+1) begin
 b=i==0; #1; c=1; #1; c=0; #1; $display("OBS %0d %b",i,obs);
end
endmodule""",[int(i==depth-1) for i in range(18)])


def test_same_tree_across_configurations_and_cli(tmp_path):
    src,c=delay(tmp_path/'p',4)
    seal=packet(src)
    tr=record(src)
    result=run(src,tr,compare=True)
    old=previous(src,tr,compare=False)['decisions']['guided']
    assert all(result['decisions']['v18'][k]==v for k,v in old.items())
    for r in result['decisions'].values():
        assert len(r['attempts'])<=24 and r['proxy_pairs']<=64
    out=tmp_path/'out'
    args=['--packet',str(src),'--out',str(out)]
    assist.main(args)
    pick=read(out/'selection.json')
    assert pick['selected']==result['decisions']['blocks']['selected'] and pick['simulations']<=25
    proposal=read(out/'proposal.json')
    assert 'N-1' in proposal['edits'][0]['after']
    extra=[delay(tmp_path/str(d),d)[0] for d in (2,7)]
    assert check_answer(src,proposal,extra)['status']=='VERIFIED'
    assert packet(src)==seal
    with pytest.raises(FileExistsError):
        assist.main(args)
    with pytest.raises(ValueError):
        assist.main(['--packet',str(src),'--out',str(src/'output')])


def test_signed_operand_still_needs_arithmetic_shift(tmp_path):
    rtl="""module unit(input signed [7:0] a,input [2:0] b,output [7:0] y);
assign y = a >> b;
endmodule"""
    edit,=kinds(tmp_path,rtl)['block-sign']
    assert '$signed(a) >>> b' in edit['after']


def test_multiline_parameter_and_numeric_token(tmp_path):
    folder,c=design(tmp_path/'p',"""module unit #(parameter SIZE =
  4)(input [7:0] a,output y);
assign y=a[SIZE*1];
endmodule""")
    _,parameters=bounds.generate(folder,c)
    assert 'SIZE' in parameters['unit.sv']
    assert not symbols_preserved([dict(file='unit.sv',before='a[SIZE*1]',after='a[4]')],parameters)
    assert symbols_preserved([dict(file='unit.sv',before="a = 1'b0;",after="a = 1'b1;")],{'unit.sv':{'b0'}})
