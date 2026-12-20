import pytest

from runtime.hardware_debug import HardwareDebug
from tools.v12.transfer.packets import seal
from tools.v13.drivers import drivers
from tools.v13.independent import compare
from tools.v13.monitor import bind
from tools.v13.write_cases import circuit


def packet(root, kind, anon, change=lambda s:s):
    rtl, _, tb, target, top, seed = circuit(kind, anon)
    config = seal(root, rtl, top, seed, 'UVM_ERROR monitor.sv(11) @ 430 ns: env [TIMEOUT] WAIT_EXPIRED',
                  checker=change(tb))
    return HardwareDebug(root, config), ['unit.sv',target,target]


@pytest.mark.parametrize('kind',['leaf','guard','child','packed'])
def test_real_growth_and_alpha_invariance(tmp_path,kind):
    a,_ = packet(tmp_path/'a',kind,False)
    b,target = packet(tmp_path/'b',kind,True)
    plain = compare(a)
    masked = compare(b)
    assert plain['stream'] == masked['stream']
    assert [p['priority'] for p in plain['proofs']] == [p['priority'] for p in masked['proofs']]
    assert tuple(target) in masked['novel']
    arms = masked['arms']
    for name in ('matched','base'):
        assert tuple(target) not in arms[name]['spans']
    assert tuple(target) in arms['full']['spans']
    assert any(('source/unit.sv',*target[1:]) in q['citations'] for q in arms['full']['replies'][:2])
    if kind=='packed':
        assert ('unit.sv',target[1]-2,target[2]-2) not in masked['stream']


@pytest.mark.parametrize('limits',[dict(depth=0),dict(nodes=0),dict(edges=0)])
def test_shared_budget(tmp_path,limits):
    d,_ = packet(tmp_path,'guard',True)
    wait,_,_ = bind(d,alpha=True)[0]
    spans,stats = drivers(d.graph,[wait,wait],**limits)
    assert stats['truncated'] and not spans


def test_conflicting_checker(tmp_path):
    d,_ = packet(tmp_path,'leaf',False,lambda s:s.replace('if(busy===','if(aux==='))
    result = compare(d)
    assert result['fallback']
    assert result['arms']['base']==result['arms']['full']
