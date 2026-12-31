from copy import deepcopy

import pytest

from tools.v14r2.isolation import save
from tools.v14r5.packet import measure
from tools.v14r6.observe import record
from tools.v17.repair import trial
from tools.v18.estimate import Estimates
from tools.v18.evaluate import coverage, targets
from tools.v18.recount import DOC, OFF, main, read, summarize
from tools.v18.witness import exhaust


def test_frozen_results_recount():
    main()


@pytest.mark.parametrize('change', ['lost','over','fork','proxy','extra','witness','alias','coverage'])
def test_tamper_is_detected(change):
    report=read(OFF/'syn.json')
    witness=read(OFF/'syn-witness.json')
    groups=read(DOC/'cohorts.json')['groups']['syn']
    uid=next(k for k,v in report['rows'].items() if v['arms']['guided']['passed'])
    row=report['rows'][uid]
    if change=='lost':
        report['rows'].pop(uid)
    elif change=='over':
        row['arms']['guided']['attempts']=25
    elif change=='fork':
        row['proxy']['status']='UNSUPPORTED'
    elif change=='proxy':
        row['proxy']['single']=193
    elif change=='extra':
        row['arms']['guided']['extra']['stress']['passed']=False
    elif change=='witness':
        witness['rows'][uid+'-guided']['tree']='invalid'
    elif change=='alias':
        groups[0]['family']='other'
    else:
        row['coverage']['union']['complete']=not row['coverage']['union']['complete']
    with pytest.raises(ValueError):
        summarize(report,groups,witness)


def test_coverage_subtracts_channels_without_losing_overlaps():
    row=dict(edit=dict(file='main.sv',line=2,after='a=b;'))
    other=deepcopy(row)
    other['edit'].update(line=3,after='c=d;')
    channels=dict(v17=[],guard=[row],state=[row],route=[other])
    target={('main.sv',2,'a=b;'),('main.sv',3,'c=d;')}
    stats,_=coverage(target,channels)
    assert stats['union']['size']==2 and stats['without_guard']['complete']
    assert stats['without_state']['complete'] and not stats['without_route']['complete']
    assert not coverage(None,channels)[0]['union']['complete']


def test_added_lines_are_unrepresentable(tmp_path):
    pub,ref=tmp_path/'public',tmp_path/'private/rtl'
    pub.mkdir()
    ref.mkdir(parents=True)
    save(pub/'case.json',dict(files=['leaf.v']))
    (pub/'leaf.v').write_text('a\nb\n')
    (ref/'leaf.v').write_text('a\nc\nb\n')
    assert targets(tmp_path) is None


def test_leaf_miter_and_unknown_rejection():
    src='module unit(input [1:0] a,output b); assign b = a[0]; endmodule'
    assert exhaust(src,src.replace('a[0]','a[0] & 1'))['differences']==0
    assert exhaust(src,src.replace('a[0]','a[1]'))['differences']==2
    unknown=src.replace('a[0]',"1'bx")
    assert exhaust(unknown,unknown)['differences']==4
    assert exhaust(src,src.replace('[1:0]','[2:0]'))['status']=='UNSUPPORTED'


def test_matching_checkpoint_replay_can_miss_edge_data(tmp_path):
    """Negative control. d has a different value at the event and the checkpoint."""
    src="""module unit(input clk,d,output reg y);
always @(posedge clk) y <= 1'b0;
endmodule
"""
    bench="""module tb;
integer i;
reg clk,d;
wire obs;
unit dut(clk,d,obs);
initial for(i=0;i<2;i=i+1) begin
  clk=0; d=0; #1; clk=1; #1; clk=0; d=1; #1;
  $display("OBS %0d %b",i,obs);
end
endmodule
"""
    (tmp_path/'unit.sv').write_text(src)
    (tmp_path/'bench.sv').write_text(bench)
    case=dict(top='unit',observe='y',files=['unit.sv'],expected=[1,1])
    save(tmp_path/'case.json',case)
    trace=record(tmp_path)
    assert trace['values']==[0,0]
    proxy=Estimates(tmp_path,case,trace)
    before=src.splitlines()[1]
    edit=dict(file='unit.sv',line=2,before=before,after=before.replace("1'b0",'d'))
    patch=[dict(kind='check',edit=edit)]
    assert proxy.status=='MATCHED' and proxy.score(patch)==0
    receipt,_=trial(tmp_path,patch,case['expected'],1)
    assert receipt['status']=='FAIL' and receipt['wrong_bits']==2
    assert measure(tmp_path)==([0,0],1)
