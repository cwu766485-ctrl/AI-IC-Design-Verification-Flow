"""Only the extra development core runs in tests. No confirmation simulations."""
import json
import shutil

import pytest

from tools.v14r2 import panel


def test_registration_independent_of_fault_labels():
    manifest=panel.registration()
    assert manifest['family_count']==8 and manifest['pairs_compared']==28
    assert manifest['max_syntax_jaccard'] < 0.70


def test_case_identity():
    keys={panel._id(f,s,v) for f in panel.PLAN['order'] for s in range(6)
          for v in panel.PLAN['variants']}
    assert len(keys)==96 and all(len(k)==24 and int(k,16)>=0 for k in keys)


def test_bit_numbering_and_last_endpoint():
    assert panel._scenarios([[15,25],[45]], [10,3], [3,3])==[
        {'samples':[15,25],'failed':True,'mismatch_bits':[0,3]},
        {'samples':[45],'failed':False,'mismatch_bits':[]}]


@pytest.mark.parametrize('anonymous',[True,False])
def test_single_difference_and_renaming(anonymous):
    mutant,clean,bench,target,windows,header=panel._render(panel.SMOKE,0,anonymous)
    assert [i for i,(x,y) in enumerate(zip(mutant.splitlines(),clean.splitlines(),strict=True),1)
            if x!=y]==[target]
    assert all(i%10==5 for window in windows for i in window)
    assert len(windows)==4
    assert header['observe'] in mutant and header['top'] in bench
    if anonymous:
        assert 'latch_cell' not in bench+clean+mutant and header['scope']!='tb.dut'


def test_reference_not_in_public_simulation():
    alternate=dict(panel.SMOKE,cases=[(w,e^1) for w,e in panel.SMOKE['cases']])
    assert panel._bench(alternate)==panel._bench(panel.SMOKE)


def test_reject_overflow_and_multiple_sites():
    with pytest.raises(ValueError,match='overflow'):
        panel._bench(dict(panel.SMOKE,cases=[((32,),0)]))
    with pytest.raises(ValueError,match='multiple marks'):
        panel._render(dict(panel.SMOKE,rtl=panel.SMOKE['rtl'].replace('~d»','~d» + «1¦0»')),0,False)


def test_history_scope(monkeypatch):
    with pytest.raises(ValueError,match='lineage'):
        monkeypatch.setitem(panel.PLAN,'order',panel.PLAN['order'][::-1])
        panel.registration()


@pytest.mark.skipif(not all(shutil.which(name) for name in ('iverilog','vvp')),reason='Icarus required')
def test_synthetic_smoke_packet_and_timing(tmp_path):
    records=panel.smoke(tmp_path/'extra')
    assert len(records)==2
    for key,record in records.items():
        assert record['status']=='MIXED' and record['failed']==[False,True,False,True]
        folder=tmp_path/'extra/public'/key
        assert {p.name for p in folder.iterdir()}=={'unit.sv','case.json','trace.vcd'}
        case=json.loads((folder/'case.json').read_text())
        assert set(case)=={'scope','top','observe','scenarios'}
        assert case['scenarios'][1]['mismatch_bits']==list(range(4))
        assert (folder/'trace.vcd').read_text().startswith('$date synthetic $end')
    with pytest.raises(FileExistsError):
        panel.smoke(tmp_path/'extra')
