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


def test_check_repair_four_sims_distinct_widths(tmp_path):
    from tools.v161.check import check_answer
    p=packet_for(tmp_path/'example')
    first=packet(p)
    change=dict(root_cause='operator',edits=[dict(file='unit.v',line=3,
        before="assign z = x - 4'd1;",after="assign z = x + 4'd1;")])
    q=tmp_path/'extra'
    q.mkdir()
    (q/'case.json').write_bytes((p/'case.json').read_bytes())
    (q/'bench.sv').write_bytes((p/'bench.sv').read_bytes())
    with pytest.raises(ValueError,match='duplicate public'):
        check_answer(p,change,q)
    (q/'bench.sv').write_text((p/'bench.sv').read_text().replace('i,result','i,{4\'b0,result}'))
    r=check_answer(p,change,q)
    assert r['status']=='VERIFIED' and r['simulations']==4
    assert [v['original_width'] for v in r['fixtures'].values()]==[4,8]
    assert packet(p)==first
    assert check_answer(p,change)['status']=='PUBLIC_ONLY'
    change['edits'][0]['after']="assign z = x & 4'd1;"
    assert check_answer(p,change,q)['status']=='FAILED'


def test_unknown_or_ambiguity_no_auto_apply(tmp_path,monkeypatch):
    p=packet_for(tmp_path/'example')
    out=tmp_path/'report'
    spec=tmp_path/'spec.md'
    spec.write_text('Increment.')
    monkeypatch.setattr(assist,'experiment',lambda *x:dict(status='PASS',simulations=1))
    assist.main(['--packet',str(p),'--spec',str(spec),'--out',str(out),'--search'])
    assert json.loads((out/'selection.json').read_bytes())['status']=='AMBIGUOUS'
    assert not (out/'proposal.json').exists()


def test_no_reference_staging(tmp_path):
    from tools.v161.check import check_answer
    p=packet_for(tmp_path/'example')
    malformed=dict(root_cause='bad',edits=[dict(file='bench.sv',line=1,
                    before='module tb;', after='')])
    with pytest.raises(ValueError,match='outside manifest'):
        check_answer(p,malformed)


def test_additional_panel_can_veto_a_public_pass(tmp_path):
    from tools.v161.check import check_answer
    p=packet_for(tmp_path/'case')
    change=dict(root_cause='operator',edits=[dict(file='unit.v',line=3,
        before="assign z = x - 4'd1;",after="assign z = x + 4'd1;")])
    extras=[]
    for n in (2,3):
        folder=tmp_path/str(n)
        folder.mkdir()
        (folder/'bench.sv').write_text((p/'bench.sv').read_text().replace('q=i+1;',f'q=i+{n};'))
        obj=json.loads((p/'case.json').read_text())
        obj['expected']=[3,4,5,6]
        (folder/'case.json').write_text(json.dumps(obj))
        extras.append(folder)
    report=check_answer(p,change,extras)
    assert report['simulations']==6 and report['status']=='FAILED'
    assert [f['passed'] for f in report['fixtures'].values()]==[True,True,False]


def test_exact_source_reach_distinguishes_budget_from_vocabulary(tmp_path):
    import shutil
    from tools.v14r5.packet import identity
    from tools.v161.reach import compare
    from tools.v161.repair import apply_answer

    folder = packet_for(tmp_path / 'failing')
    ref = tmp_path / 'fixed'
    shutil.copytree(folder, ref)
    pool = edits.alternatives(folder, edits.read(folder / 'case.json'))
    goal = apply_answer(ref, assist.answer(pool[0]))
    decision = dict(inputs=packet(folder), count=len(pool), candidates={},
                    choices={'selected': {'tried': [0]}, 'other': {'tried': [1]}})
    checks = {prefix + k: {'tree': t} for prefix in ('public_', 'private_')
              for k, t in [('fixed', goal), ('original', identity(folder))]}
    assert compare(folder, decision, checks)['exact_tree_tried'] == {'selected': True, 'other': False}
    (ref / 'unit.v').write_text((ref / 'unit.v').read_text() + '// Different text\n')
    for prefix in ('public_', 'private_'):
        checks[prefix + 'fixed']['tree'] = identity(ref)
    assert not compare(folder, decision, checks)['exact_tree_found']
    checks['public_fixed']['tree'] = goal
    with pytest.raises(ValueError, match='fixture identity'):
        compare(folder, decision, checks)
