from copy import deepcopy
import math
from pathlib import Path
from types import SimpleNamespace

import pytest
from tools.v14.admit import choose, fits, features, dynamic
from tools.v14.evaluate import counterfactual, check_history, paired, ablations
from tools.v14.isolate import code, bridge
from tools.v14.package import safe
from tools.v14.rank_infer import FEATURES, score
from tools.v14.run import main

A,B,C = [('unit.sv',lo,hi) for lo,hi in [(1,2),(2,3),(5,5)]]


def test_atomic_skip_preserves_later_fit():
    result,log = choose([], {A:0,B:0,C:1}, (1,2))
    assert list(result)==[C] and log[0]['refused']==['count','lines']
    assert log[1]['before']==[1,2]


def test_overlapping_lines_once():
    result,log = choose([A], {A:0,B:1}, (2,3))
    assert set(result)=={A,B} and log[0]['extra']==1


def test_protected_exceeds_limit():
    assert choose([A],{A:1},(2,1))==(None,[])
    assert not fits([A,B],(1,99))


def test_tie_never_split_by_spelling():
    assert all(not choose([],{k:(0,) for k in seq},(1,10))[0] for seq in [(B,C),(C,B)])


def test_best_overlapping_counterfactual():
    batches=[dict(spans=[A,C]),dict(spans=[B])]
    data=dict(p0=dict(spans=[('unit.sv',4,4)]),strong=[],log={
        a:dict(budget=(2,3),batches=batches) for a in ['A0','A1']})
    result=counterfactual(data,2)
    assert result['single'] and result['whole'] and result['strong_only']


def test_cross_instance_and_dynamic_guard_are_not_proof():
    a=dict(id=0,kind='ASSIGNMENT',sequential=False,clocks=[],targets=['b.x'],
           target_accesses=[('b.x',None)],guards=[{'polarity':True}])
    g=SimpleNamespace(constructs=[a],edges=[dict(assignment=0,target='a.x')],nodes={'b.x':{'width':1}})
    p=dict(path=[('write',0,None,None)],possible=True,target='b.x',kind='CONTROL')
    x=features(g,{A:p},{A:dict(forward=[0])},[A,C],'b.x')
    assert x[C]['x']['uncertain'] and not x[C]['x']['inverse_reg_depth']
    assert not any(x[A]['x'][k] for k in ['both_paths','on_control','on_observed_bit','unique_driver'])
    p['possible']=False
    x=features(g,{A:p},{A:dict(forward=[0])},[A],'b.x')[A]['x']
    assert not x['both_paths'] and x['on_control'] and x['on_observed_bit']


def test_missing_wave_does_not_invent_samples(tmp_path):
    assert dynamic(None,{},tmp_path/'absent.vcd')=={}


@pytest.mark.parametrize('value',[math.nan,math.inf,-0.2,1.1,True,'foo'])
def test_bad_feature_rejected(value):
    with pytest.raises(ValueError):
        score(dict(features=list(FEATURES),weights=[0]*12),dict.fromkeys(FEATURES,value))


def test_kit_rank_inference_has_no_identity():
    values=dict.fromkeys(FEATURES,0)
    model=dict(features=list(FEATURES),weights=[1.0]*12)
    assert score(model,values)==0
    with pytest.raises(ValueError):
        score(model,dict(values,task_id=0))


def test_predictor_allowlist():
    files=code()
    assert all(not any(x in name for x in ['campaign_evaluator','corpus','train','fit.py','score.py','tests/','.git'])
               for name in files)
    assert 'benchmark(' not in bridge() and 'def deliver(' in bridge()


def test_history_is_immutable_except_rejected_rendering_order():
    a=dict(spans=[],replies=[{'bytes':1}],audit=dict(groups=[],rejected=[[A,B]]))
    old={'arms':{'base':{},'contrast':a}}
    current={'p0':{},'arms':{'A0':deepcopy(a)}}
    current['arms']['A0']['audit']['rejected'][0].reverse()
    assert check_history(current,old)
    current['arms']['A0']['replies'][0]['bytes']=2
    with pytest.raises(ValueError):
        check_history(current,old)


def test_blocked_is_never_success():
    rows=[dict(cohort='x',variant='plain',pair=1,arm=f'A{i}',pool=True,top5=False,
               mrr=0.1,blocked=i==2,two=i!=2) for i in range(6)]
    z=ablations(rows)[1]
    assert z['comparable']==0 and z['lower_delta']==-1 and z['upper_delta']==0


def test_pairs_require_both_renderings():
    with pytest.raises(ValueError):
        paired([dict(cohort='x',family='q',pair=1,arm='A0',variant='plain')])


@pytest.mark.parametrize('value',[b'/home/person/private',b'/tmp/raw',b'{"target": 18}',b'Authorization: Bearer 123'])
def test_private_export_rejected(value):
    assert not safe(value)


def test_confirm_requires_registered_directory(tmp_path):
    with pytest.raises(SystemExit):
        main(['confirm','--out',str(tmp_path/'unexpected')])


def test_independent_audit_rejects_dynamic_leak_or_broken_tie():
    from tools.v14.audit_ranking import audit
    model = {'weights':[0.0]*12, 'features':list(FEATURES)}
    data = dict(p0={'spans':[A]}, strong=[], binding={'protocol':'loop'},
                universe=[dict(span=k,meta={'x':dict.fromkeys(FEATURES,0)}) for k in (A,B)],
                log={'A4':dict(budget=[64,96],retain=False,fallback=None,
                               batches=[dict(priority=[0],spans=[A,B])])},dynamic=[{}])
    data['log']['A5']=dict(budget=[64,96],retain=False,fallback=None)
    assert audit(data,model,2)['min_equal_vector']==2
    data['log']['A4']['batches'][0]['spans']=[A]
    with pytest.raises(ValueError,match='score drift'):
        audit(data,model,2)
    data['universe'][0]['meta']['x']['guard_active']=1
    with pytest.raises(ValueError,match='dynamic leakage'):
        audit(data,model,2)


def test_model_cannot_break_identical_feature_ties_by_row_index():
    from tools.v14.rank_infer import groups
    model=dict(features=list(FEATURES),weights=[1.0]*12)
    x=dict.fromkeys(FEATURES,0)
    assert groups(model,[x,dict(x,inverse_distance=1e-10),dict(x,on_control=1)])==[[2],[0,1]]


def test_archive_rejects_extra_private_file(tmp_path):
    from tools.v14.package import verify_zip
    from zipfile import ZipFile
    path=tmp_path/'audit.zip'
    with ZipFile(path,'w') as archive:
        archive.writestr('oracle/truth.json','{}')
    with pytest.raises(ValueError,match='unexpected zip'):
        verify_zip(path)
