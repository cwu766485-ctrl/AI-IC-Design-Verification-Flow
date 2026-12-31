from hashlib import sha256
from pathlib import Path
import json
import subprocess
import sys

import pytest

from tools.v16 import active, learn, policy


def example(driver='x', out='y'):
    case = dict(observe=out, expected=[0]*12)
    trace = dict(values=[0, 1]*6, probes=[{driver:k%2, out:k%2} for k in range(12)],
                 dependencies=[dict(signal=driver,target=out,priority=[0,0,1])])
    return case,trace


def test_fixed_shape_and_renaming():
    pairs = [policy.options(*example(*keys)) for keys in [('fire','done'),('q98','q11')]]
    assert [(a.at,a.features) for a in pairs[0]] == [(a.at,a.features) for a in pairs[1]]
    assert len(pairs[0])==4 and all(len(a.features)==24 and len(a.at)<=8 for a in pairs[0])
    for strategy in policy.STRATEGIES:
        assert len({p.index(policy.choose(p,strategy,active.weights())) for p in pairs})==1
    assert policy.choose(pairs[0],'fixed').signal=='fire'


def test_unknown_probe_is_not_zero_and_passing_case_has_no_action():
    case,trace=example()
    for row in trace['probes']:
        row['x']=None
        row['y']=0
    opts=policy.options(case,trace)
    assert opts and {o.signal for o in opts}=={'y'}
    for row in trace['probes']:
        row['y']=None
    assert not policy.options(case,trace)
    assert policy.choose([],'learned') is None
    case,trace=example()
    trace['values']=case['expected']
    assert not policy.options(case,trace)


def test_greedy_information_and_exact_reward():
    case,trace=example()
    for row in trace['probes']:
        row['x']=0
    selected=policy.choose(policy.options(case,trace),'information')
    assert selected.signal=='y' and selected.features[17]==pytest.approx(1)
    assert learn.hit(selected,dict(target='y',changed=[1]))==1
    assert learn.hit(selected,dict(target='y',changed=[10]))==0
    assert learn.hit(selected,dict(target='x',changed=[1]))==0
    assert learn.hit(None,{})==0
    assert policy.information([0,0],[0,1])==0


def test_model_and_corpus_fail_closed(tmp_path,monkeypatch):
    monkeypatch.setattr(active,'ARTIFACTS',tmp_path)
    (tmp_path/'policy.json').write_bytes((policy.ARTIFACTS/'policy.json').read_bytes()+b' ')
    with pytest.raises(ValueError,match='policy changed'):
        active.weights()
    (tmp_path/'manifest.json').write_text('{}')
    with pytest.raises(ValueError,match='unexpected corpus'):
        learn.export(tmp_path,tmp_path/'num')
    assert not (tmp_path/'num').exists()


def test_frozen_fit_and_disjoint_pairs():
    for manifest in ('corpus_freeze','training','frozen'):
        for line in (policy.ARTIFACTS/(manifest+'.sha256')).read_text().splitlines():
            digest,name=line.split()
            assert sha256((policy.ARTIFACTS.parents[1]/name).read_bytes()).hexdigest()==digest
    split=json.loads((policy.ARTIFACTS/'corpus_split.json').read_bytes())
    predictions=json.loads((policy.ARTIFACTS/'predictions.json').read_bytes())
    paired={}
    for x in predictions:
        assert x['family'] not in split['train'] and x['family'] in split[x['split']]
        assert paired.setdefault(x['pair'],(x['family'],x['chosen']))==(x['family'],x['chosen'])
    assert (len(predictions),len(paired))==(816,408)


def test_active_help_and_output_separation(tmp_path):
    message=subprocess.check_output([sys.executable,'-B',str(policy.ARTIFACTS.parents[1]/'aicflow'),
                                     'active','--help'],text=True)
    assert '--policy {fixed,learned}' in message
    with pytest.raises(ValueError,match='output inside input'):
        active.main(['--packet',str(tmp_path),'--spec','unused','--out',str(tmp_path/'unsafe')])
