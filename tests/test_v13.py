from types import SimpleNamespace
import pytest
from runtime.hardware_debug import HardwareDebug
from tools.v12.transfer.packets import seal
from tools.v13.challenge import fixture
from tools.v13.model import run,seeds
from tools.v13.monitor import bind
from tools.v13.structure import supplement


def example(root,j=1,anon=False,change=lambda t:t,line=11,msg='WAIT_EXPIRED'):
    rtl,_,tb,_,top,seed=fixture('prefix',j,anon)
    config=seal(root,rtl,top,seed,f'UVM_ERROR monitor.sv({line}) @ 430 ns: env [TIMEOUT] {msg}',checker=change(tb))
    return HardwareDebug(root,config)


@pytest.mark.parametrize('j',[0,1])
@pytest.mark.parametrize('anon',[False,True])
def test_binding(tmp_path,j,anon):
    d=example(tmp_path,j,anon)
    (wait,event,citation),meta=bind(d)
    assert meta['protocol']==('loop' if j else 'deadline')
    assert d.graph.nodes[wait]['direction']=='Out'
    assert d.graph.nodes[event]['direction']=='In'
    d.store.resolve(citation)
    result=run(d,True,True)
    assert result['arms']['C4']==result['arms']['M2']
    assert result['arms']['post']==result['arms']['C3']


@pytest.mark.parametrize('old,new',[
    ('engine dut','engine second(); engine dut'),('engine dut','other dut'),
    ('.pending(busy)','.pending(wrong.busy)'),('negedge','posedge'),
    ('rst=0','rst=1'),('req=1','req=0'),('req=1',"req=1'bx"),
    ('busy===1', 'busy!==1'),('count<40','count<80'),
    ('WAIT_EXPIRED','CANCEL'),('rst=0','wait(aux); rst=0'),
    ('module tb;', '`define CONDITION 1\nmodule tb;')])
def test_reject(tmp_path,old,new):
    d=example(tmp_path,change=lambda t:t.replace(old,new))
    assert not bind(d)[0]
    arms=run(d,True,True)['arms']
    assert arms['C4']==arms['C0']


def test_log_and_wave(tmp_path):
    d=example(tmp_path,line=12)
    assert not bind(d)[0]
    d.failure.update(line=11,message='cancel')
    assert not bind(d)[0]
    d.failure.update(message='WAIT_EXPIRED')
    from test_transfer_witness import fixture as wave_fixture, RESET, ACCEPT, DONE
    root=tmp_path/"wave"
    root.mkdir()
    d,_=wave_fixture(root,[RESET,ACCEPT,DONE])
    assert not bind(d)[0]
    arms=run(d,True,True)['arms']
    assert arms['C4']==arms['C0']


def test_strong():
    d=SimpleNamespace(seed_records=[dict(group='assertion',signal='x')],seeds=['x','y'],config={'seed_limit':2})
    assert seeds(d,'w','r')==['x','w']


@pytest.mark.parametrize('kind,index,n',[('SIGNAL',None,0),('MEMORY','2',0),('MEMORY',None,1)])
def test_memory(kind,index,n):
    e=dict(source='a',target='b',target_select=dict(kind='element',index=index),assignment=0,location=True,kind='CONTROL')
    g=SimpleNamespace(nodes={'b':dict(kind=kind)},edges=[e])
    assert len(supplement(g))==n
    assert e['target_select']['index']==index
    if n:
        assert g.edges[1]['possible_memory_write']==0
