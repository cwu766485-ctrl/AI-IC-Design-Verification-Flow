import pytest

from tests.test_v17_repair import design
from tools.v14r2.isolation import read
from tools.v14r5.packet import packet
from tools.v14r6.observe import record
from tools.v17.repair import search
from tools.v18 import assist, generate
from tools.v18.estimate import Machine, Estimates
from tools.v18.search import run, key

EXAMPLE = """module main(input [3:0] x, input [3:0] y, output [7:0] z);
reg q, t;
reg [3:0] latch;
always @(posedge x[0]) begin
    if (y[1]) q <= 1;
    if (y[2]) t <= q;
    if (y[3]) latch <= y;
end
assign z={q,t,2'b00,latch};
endmodule
"""


def test_guards_and_completion(tmp_path):
    src=design(tmp_path/'src')
    (src/'main.v').write_text(EXAMPLE)
    rows=generate.proposals(src,read(src/'case.json'))
    kinds={r['kind'] for r in rows}
    assert {'state-enable','state-complete','guard-compose','guard-rebind','state-load'}<=kinds
    assert all(r['edit']['file']=='main.v' for r in rows)
    assert any('y[1] && y[2]' in r['edit']['after'] for r in rows)
    assert any('else if (y[2]) q <= 0;' in r['edit']['after'] for r in rows)
    assert any('latch <= x;' in r['edit']['after'] for r in rows)
    assert not any('posedge' in r['edit']['after'] for r in rows)
    assert len(set(key(r) for r in rows))==len(rows)


def test_simultaneous_updates_and_case():
    src="""module m(input c, input [1:0] a,output reg x,output reg y,output [1:0] z);
always @(posedge c) begin
 case(a)
   1: x <= 1;
   2: x <= 0;
   default: x <= x;
 endcase
 y <= x;
end
assign z={x,y};
endmodule"""
    m=Machine(src,{'top':'m','observe':'z'})
    assert m.predict([{'c':1,'a':v} for v in [1,0,2,3]],None)==[2,3,1,0]


def test_estimate_requires_full_replay(tmp_path):
    src=design(tmp_path/'src')
    tr=record(src)
    case=read(src/'case.json')
    assert Estimates(src,case,tr).status=='MATCHED'
    tr['values'][-1] ^= 1
    assert Estimates(src,case,tr).status=='UNMATCHED'
    tr['pins'][0]['x']=None
    assert Estimates(src,case,tr).status=='UNSUPPORTED'


def test_campaign_matches_baseline_and_cli(tmp_path):
    root=design(tmp_path/'src')
    before=packet(root)
    tr=record(root)
    baseline=search(root,tr)['decisions']['joint']['24']
    report=run(root,tr)
    assert report['decisions']['v17']==baseline
    assert report['proxy']['single']<=192 and report['proxy']['pairs']<=64
    assert report['pool']>=len(report['vocabulary']['v17'])
    for rec in report['decisions'].values():
        assert len(rec['attempts'])<=24
    out=tmp_path/'out'
    assist.main(['--packet',str(root),'--out',str(out)])
    pick=read(out/'selection.json')
    assert pick['simulations']<=25
    assert pick['attempts']==report['decisions']['guided']['attempts']
    assert pick['status']=='UNIQUE' and len(read(out/'proposal.json')['edits'])==2
    assert packet(root)==before


def test_unknown_falls_back(tmp_path):
    root=design(tmp_path/'src')
    tr=record(root)
    tr['pins']=[{} for p in tr['pins']]
    report=run(root,tr)
    assert report['proxy']['single']==report['proxy']['pairs']==0
    assert report['decisions']['guided']==report['decisions']['expanded']


def test_cli_output_cannot_nest(tmp_path):
    root=design(tmp_path/'src')
    with pytest.raises(ValueError,match='inside'):
        assist.main(['--packet',str(root),'--out',str(root/'result')])
