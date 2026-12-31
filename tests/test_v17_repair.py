import json
from pathlib import Path

import pytest

from tools.v14r5.packet import packet
from tools.v14r6.observe import record
from tools.v17 import assist, repair, links, vocabulary
from tools.v161.check import check_answer


def design(directory):
    directory.mkdir()
    (directory/'leaf.v').write_text("""module leaf(input [3:0] a,output [3:0] b);
assign b = a - 4'd1;
endmodule
""")
    (directory/'main.v').write_text("""module main(input [3:0] x, input [3:0] y, output [7:0] z);
wire [3:0] t;
wire [3:0] r;
leaf u(x,t);
assign r = y - 4'd2;
assign z = {r,t};
endmodule
""")
    (directory/'bench.sv').write_text("""module tb;
integer i;
reg [3:0] a,b;
wire [7:0] obs;
main dut(a,b,obs);
initial for(i=0;i<16;i=i+1) begin
  a=i; b=i^3; #1; $display("OBS %0d %b",i,obs);
end
endmodule
""")
    (directory/'case.json').write_text(json.dumps(dict(files=['leaf.v','main.v'],top='main',
        expected=[((((i^3)+2)%16)<<4)|((i+1)%16) for i in range(16)],observe='z')))
    return directory


def test_pack_and_observed_runs():
    assert repair.error_bits([1,2],[2,3],2)==259
    with pytest.raises(ValueError):
        repair.error_bits([1],[2,3],2)
    assert not links.episodes([1],[1])
    assert '2 failing' in links.episodes([0,0,0,0],[1,1,0,3])
    assert 'intermittent 0x2' in links.episodes([0,0,0,0],[1,1,0,3])


def test_joint_can_recover_two_files_without_modifying_input(tmp_path):
    root = design(tmp_path/'inputs')
    before = packet(root)
    trace = record(root)
    r = repair.search(root, trace, cap=24, compare=True)
    for name in ('legacy','single'):
        assert not r['decisions'][name]['24']['selected']
    key = r['decisions']['joint']['24']['selected']
    assert key and {e['file'] for e in r['results'][key]['edits']}=={'main.v','leaf.v'}
    for strategy in r['decisions'].values():
        assert len(strategy['24']['attempts'])<=24
    assert packet(root)==before
    assert links.evidence(root,trace,'spec')[1]['linked']


def test_cli_only_writes_proposal_in_new_directory(tmp_path):
    root = design(tmp_path/'inputs')
    spec = tmp_path/'spec'
    spec.write_text('test')
    out = tmp_path/'report'
    args = ['--packet',str(root),'--spec',str(spec),'--out',str(out),'--search','24']
    assist.main(args)
    assert check_answer(root,json.loads((out/'proposal.json').read_text()))['status']=='PUBLIC_ONLY'
    assert json.loads((out/'selection.json').read_text())['simulations']<=25
    with pytest.raises(FileExistsError):
        assist.main(args)


def test_strict_public_ambiguity():
    data={k:dict(status='PASS',edits=[1]*n) for k,n in zip('abc',[1,2,2])}
    assert repair.choose('bc',data)['status']=='AMBIGUOUS'
    assert repair.choose('abc',data)['selected']=='a'
    assert repair.choose([],data)['status']=='UNKNOWN'


def test_scope_and_competing_definitions():
    proof = dict(priority=[0,1,1], target='u.q', span=['a.sv',2,2])
    trace = {'dependencies':[proof,dict(proof,span=['a.sv',4,4]),
                              dict(proof,target='v.q',span=['b.sv',2,2])]}
    graph = links.index(trace,[])
    assert graph.relation(('a.sv',2),('a.sv',4))==0
    assert graph.relation(('a.sv',2),('b.sv',2))==2
    graph = links.index(trace,[dict(signal='v.q',target='u.d'),dict(signal='u.d',target='u.q')])
    assert graph.relation(('a.sv',2),('b.sv',2))==1


def test_no_coincident_edits_or_unknown_deltas():
    graph = links.index({'dependencies':[]},[])
    rows = [dict(edit=dict(file='x',line=n)) for n in [1,1,2,3]]
    pairs = repair.plans(rows,graph,[1,2,1,None],3,True)
    assert pairs[0]==(1,2) and (0,1) not in pairs
    assert all(3 not in pair for pair in pairs)


def test_changed_packet_is_rejected(tmp_path):
    p = design(tmp_path/'inputs')
    with pytest.raises(ValueError,match='input drift'):
        repair.search(p,dict(inputs={}))
    with pytest.raises(ValueError,match='unsupported'):
        repair.search(p,{},cap=100)


def test_typed_register_routes_stay_in_scope(tmp_path):
    root = design(tmp_path/'inputs')
    (root/'main.v').write_text("""module main(input [3:0] x, input [3:0] y, output [7:0] z);
reg [3:0] a,b;
always @(posedge x[0]) begin
  a <= x;
  b <= y;
end
assign z = {a,b};
endmodule
""")
    entries = vocabulary.expansions(root, json.loads((root/'case.json').read_text()))
    assert {x['edit']['after'] for x in entries if x['kind']=='register-source'}=={'a <= y;', 'b <= x;'}
