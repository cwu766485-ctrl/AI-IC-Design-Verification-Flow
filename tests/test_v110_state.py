"""Time-relative hypotheses and their failure boundaries."""
import pytest
from tests.test_v19_repair import design
from tools.v14r5.packet import measure,packet
from tools.v14r6.observe import record
from tools.v14r5.brief import bind
from tools.v161.check import check_answer
from tools.v19.search import run as legacy
from tools.v110 import state,events,search
from tools.v110.compat import profile,separated

RTL="""module unit(input clk,e,input [3:0] d,output reg [3:0] y);
always @(posedge clk) y <= d;
endmodule"""


def pattern(path,debug='',order='1011001010'):
    vectors,wanted=[],[]
    y=0
    for i,enable in enumerate(order):
        data=(3*i+2)%16
        if enable=='1':
            y=data
        wanted.append(y)
        vectors.append(f'e={enable}; d={data}; #1; c=1; #1; c=0; #1; $display("OBS %0d %b",k,out); k=k+1;')
    return design(path,RTL,'''module tb; reg c=0,e; reg[3:0] d; wire [3:0] out;
integer k=0;
unit dut(c,e,d,out);
initial begin
''' + debug + '\n'.join(vectors) + '\nend endmodule',wanted)


def test_state_trace_replay(tmp_path):
    root,c=pattern(tmp_path/'p')
    trace=record(root)
    orig=legacy(root,trace,compare=False)
    result=search.run(root,trace,compare=True)
    assert result['decisions']['v19']==orig['decisions']['blocks']
    assert not result['problems']
    assert all(len(r['attempts'])<=24 for r in result['decisions'].values())
    assert all(len(v)<=160 for v in result['inventory'].values())
    rows=state.proposals(root,c,trace)
    assert any(r['kind']=='phase-hold' for r in rows)
    assert all('!e ' not in x['edits'][0]['after'] for x in rows if x['kind']=='phase-hold')
    pick=result['decisions']['temporal']['selected']
    assert pick
    answer=dict(root_cause='Transfer must hold',edits=result['results'][pick]['edits'])
    extra,_=pattern(tmp_path/'x',order='11010111000')
    assert check_answer(root,answer,extra)['status']=='VERIFIED'


def test_separate_channel_without_input_change(tmp_path):
    src,_=pattern(tmp_path/'fixture','$display("diagnostic only");')
    before=packet(src)
    with pytest.raises(ValueError):
        measure(src)
    with profile('separate'):
        result=measure(src)
        assert result[1]==4 and record(src)['values']==result[0]
    assert before==packet(src)
    with pytest.raises(ValueError):
        measure(src)


def test_no_unrecognized_writer():
    with pytest.raises(ValueError):
        separated('initial $display("other");')


def test_forward_reference_explicit_only(tmp_path):
    root,c=design(tmp_path/'p',"""module unit(output y);
assign y=next_bit;
logic next_bit;
endmodule""")
    with pytest.raises(ValueError):
        bind(root,c)
    with profile('forward'):
        bind(root,c)
    with pytest.raises(ValueError):
        bind(root,c)


def test_forward_is_not_ignore_unknowns(tmp_path):
    root,c=design(tmp_path/'p','module unit(output y); assign y=nowhere; endmodule')
    with profile('forward'),pytest.raises(ValueError):
        bind(root,c)


def test_state_domain_boundary(tmp_path):
    root,c=design(tmp_path/'p','''module unit(input a,b,d,output reg y);
reg s;
always @(posedge a) s<=d;
always @(posedge b) y<=s;
endmodule''')
    assert state.proposals(root,c,dict(pins=[],probes=[]))==[]
    assert events.proposals(root,c,dict(pins=[],probes=[]))==[]


@pytest.mark.parametrize('other',('s','latch3','m21'))
def test_adjacent_stage_alpha(tmp_path,other):
    root,c=design(tmp_path/'p',f'''module unit(input a,d,output reg y);
reg {other};
always @(posedge a) {other}<=d;
always @(posedge a) y<={other};
endmodule''')
    rows=state.proposals(root,c,dict(pins=[],probes=[]))
    assert any(r['kind']=='stage-bypass' and 'y<=d;' in r['edits'][0]['after'] for r in rows)


def test_grouped_write_select(tmp_path):
    root,c=design(tmp_path/'p','''module stage(input a,b,c,d, output y);
assign y=a^b^c^d;
endmodule
module unit(input a,b,c,d,i,j,output y);
stage m(.a(i==1?a:b),
.b(i==1?c:d),
.c(i==0?a:d),
.d(i==0?b:c),.y(y));
endmodule''')
    assert not state.proposals(root,c,dict(pins=[],probes=[]))
    p=root/'unit.sv'
    p.write_text(p.read_text().replace('i==0?b:c','i==1?b:c'))
    row,=state.proposals(root,c,dict(pins=[],probes=[]))
    assert row['kind']=='peer-select' and 'i==1?a:d' in row['edits'][0]['after']


def test_event_recurrence():
    seq=[0,0,1,1,1,0,1,0,1,0]
    actual=[1-v for v in seq]
    assert events.explain([('e',seq)],actual,seq,'q')[0]=='e'
    assert not events.explain([('e',[None]*10)],actual,seq,'q')
    assert not events.explain([('e',seq)],seq,seq,'q')


def test_counter_advance(tmp_path):
    root,c=design(tmp_path/'p','''module unit(input clk, output reg [4:0] y);
always @(posedge clk)
 if(y==12) y<=0; else y<=y+1;
endmodule''')
    row,=events.proposals(root,c,dict(pins=[],probes=[]))
    assert row['kind']=='event-advance' and '(y+1)' in row['edits'][0]['after']
