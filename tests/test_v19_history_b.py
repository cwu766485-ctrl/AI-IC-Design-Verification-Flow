"""Checks for the frozen historical B coordinator. Never execute upstream code."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.v14r5.packet import packet
from tools.v19 import history_b as h


def test_owner_and_parent_constraints(monkeypatch):
    inventory=h.cohort()
    assert h.sha256(h.encoded(inventory)).hexdigest()==(
        '5d43faa3ae2ef49432c0a5a6a20f1a9b802e8ae2dfaea037c37c7a9691ee5bc8')
    assert len({p['repo'].split('/')[0].lower() for p in inventory.values()})==4
    for p in inventory.values():
        assert 'n'<=p['repo'][0].lower()<='z'
        assert p['kind']=='natural'
        assert len({Path(x).name for x in p['paths']})==len(p['paths'])
        assert len(p['fix'])==len(p['parent'])==40 and p['parent']!=p['fix']
    monkeypatch.setattr(h,'SELECTION',h.SELECTION+' ')
    with pytest.raises(ValueError,match='selection drift'):
        h.cohort()


def test_parent_drift_fails_before_export(tmp_path,monkeypatch):
    monkeypatch.setattr(h,'subprocess',SimpleNamespace(check_output=lambda cmd:b'wrong\n'))
    with pytest.raises(ValueError,match='wrong parent'):
        h.generate(tmp_path/'repos',tmp_path/'data')
    assert not (tmp_path/'data/ids.json').exists()


@pytest.fixture
def synthetic_tree(tmp_path,monkeypatch):
    root=tmp_path/'repos'
    inventory={str(root/p['repo']):p for p in h.cohort().values()}
    def obj(cmd):
        assert cmd[:5]==['git','--no-replace-objects','-c','protocol.allow=never','-C']
        p=inventory[cmd[5]]
        if cmd[6]=='rev-parse':
            assert cmd[7:]==[p['fix']+'^1']
            return (p['parent']+'\n').encode()
        assert cmd[6:8]==['cat-file','blob']
        rev,name=cmd[8].split(':')
        assert rev in (p['parent'],p['fix']) and name in p['paths']
        return (rev+' '+name).encode()
    monkeypatch.setattr(h,'subprocess',SimpleNamespace(check_output=obj))
    out=tmp_path/'data'
    h.generate(root,out)
    return out


def test_parent_only_flat_export(synthetic_tree):
    out=synthetic_tree
    inventory=h.cohort()
    assert list(inventory)==h.read(out/'ids.json')
    assert h.read(out/'export/projects.json')==inventory
    for uid,p in inventory.items():
        folder=out/uid
        allowed={Path(x).name for x in p['paths']}|{'bench.sv','case.json'}
        assert set(packet(folder/'public'))==allowed
        for name in p['paths']:
            for side,rev in [('public','parent'),('private/rtl','fix')]:
                assert (folder/side/Path(name).name).read_text()==p[rev]+' '+name
        for side in h.SPLITS:
            bench=(folder/side/'bench.sv').read_text()
            assert all(x not in bench for x in (uid,p['repo'],p['fix'],p['parent']))
            assert h.OBS in bench
    with pytest.raises(FileExistsError):
        h.generate(out.parent/'repos',out)


@pytest.mark.parametrize('fn',h.DESIGNS)
def test_public_extra_stress_are_distinct_deterministic_and_bounded(fn):
    generated=[fn(n) for n in range(3)]
    assert generated==[fn(n) for n in range(3)]
    assert len({item[0] for item in generated})==1
    assert len({item[2] for item in generated})==3
    assert len({tuple(item[3]) for item in generated})==3
    for top,outputs,bench,values in generated:
        assert len(set(outputs))==len(outputs)
        assert top in bench and bench.count('tick(')==len(values)+1
        assert 0<len(values)<=8192 and all(isinstance(v,int) and 0<=v<1<<80 for v in values)


@pytest.mark.parametrize('n',[0,1,2])
def test_magnitude_includes_last_and_negative_extreme(n):
    width,window=[(8,4),(12,3),(17,7)][n]
    sequence=h.magnitude(n)[3]
    assert sequence[0]==1<<(width+1)
    assert sequence[window]==(3<<width)|(1<<(width-1))
    assert sequence[2*window]==(3<<width)|11


@pytest.mark.parametrize('n',[0,1,2])
def test_exact_word_length_and_idle(n):
    width=[8,6,13][n]
    sequence=h.serializer(n)[3]
    assert sequence[:width+2]==[0]+[3]*width+[0]


@pytest.mark.parametrize('n',[0,1,2])
def test_dual_port_allocation_and_release(n):
    sequence=h.station(n)[3]
    assert [x>>73 for x in sequence[:6]]==[0,15,15,15,10,0]
    assert [(x>>70)&7 for x in sequence[1:4]]==[7,0,7]


@pytest.mark.parametrize('n',[0,1,2])
def test_eight_data_bits_and_frame_timing(n):
    period=[4,7,11][n]
    sequence=h.transmitter(n)[3]
    assert sequence[:2]==[3,3]
    symbols=[0,1,0,1,0,0,1,0,1,1]
    assert sequence[2:2+period*10]==[bit for bit in symbols for _ in range(period)]
    assert sequence[2+period*10]==3


def test_reject_clean_original(synthetic_tree,monkeypatch):
    def fake(folder):
        return h.read(folder/'case.json')['expected'],1
    monkeypatch.setattr(h,'measure',fake)
    with pytest.raises(ValueError,match='differential control'):
        h.preflight(synthetic_tree)


def test_reject_faulty_reference(synthetic_tree,monkeypatch):
    def fake(folder):
        return [v^1 for v in h.read(folder/'case.json')['expected']],1
    monkeypatch.setattr(h,'measure',fake)
    with pytest.raises(ValueError,match='differential control'):
        h.preflight(synthetic_tree)
