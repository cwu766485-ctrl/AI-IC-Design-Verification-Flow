"""Development-only checks. No download, source cache or confirmation trial required."""
from hashlib import sha256
import re
import pytest

from tools.v14r3 import open_set as op


def test_project_pins_and_unique_sites():
    projects = list(op.PLAN['projects'].values())
    assert len({p['repo'] for p in projects}) == 3
    assert len({p['sha256'] for p in projects}) == 3
    for p in projects:
        assert re.fullmatch('[a-f0-9]{40}', p['commit'])
        assert re.fullmatch('[a-f0-9]{64}', p['sha256'])
        assert len({s[0] for s in p['sites']}) == len(p['sites']) == 6
        assert not ({s[0] for s in p['specialize']} & {s[0] for s in p['sites']})
        assert all(old != new for _,old,new in p['sites'])


def test_only_pinned_regular_files(monkeypatch, tmp_path):
    monkeypatch.setenv('AICFLOW_R3_UPSTREAM', str(tmp_path))
    pin = sha256(b'test').hexdigest()
    path = tmp_path/'example.v'
    path.write_bytes(b'test')
    assert op._source(path.name, pin) == 'test'
    (tmp_path/'link.v').symlink_to(path)
    with pytest.raises(ValueError, match='missing'):
        op._source('link.v', pin)
    path.write_bytes(b'drift')
    with pytest.raises(ValueError, match='drift'):
        op._source(path.name, pin)


def test_lexical_rename_and_edit():
    src = "// a b c\nmodule ex(input a, output b);\nassign b = a ^ 1'b1;\nendmodule\n"
    alias, mapping = op._rename(src)
    assert alias.startswith('// a b c\n')
    assert set(mapping) == {'ex','a','b'} and alias.count(mapping['a']) == 2
    assert "1'b1" in alias
    edited = op._edit(src, (3, '^', '|'))
    assert edited.splitlines()[2] == "assign b = a | 1'b1;"
    with pytest.raises(ValueError, match='unexpected site'):
        op._edit(src,(3,'a','b'))


@pytest.mark.parametrize('family,counts', [('axis',(48,96)), ('serv',(160,280)), ('wb2axip',(100,180))])
def test_transactions_disjoint_and_observations_exact(family, counts):
    public, hidden = op._vectors(family)
    assert not (set(public) & set(hidden))
    assert (public, hidden) == op._vectors(family)
    for vectors, size in zip((public,hidden),counts,strict=True):
        bench, expected = op._bench(family, 'unit', vectors)
        assert re.findall(r'\$display\("OBS %0d %b", (\d+), observed\);', bench) == list(map(str,range(size)))
        assert len(expected) == size and min(expected)>=0
        assert max(expected)<(2 if family=='serv' else 256)
        assert '$finish(0)' in bench and '$dump' not in bench
        assert 'expected' not in bench


def test_msb_and_non_power_of_two_requests():
    assert op._bench('axis', 'unit', [1,7,16,127,224])[1] == [1,4,16,64,128]


def test_word_arithmetic_lsb_first_with_wrap():
    _, bits = op._bench('serv','unit',[('sub',1,3),('add',253,6)])
    assert bits == [0,1,1,1,1,1,1,1, 1,1,0,0,0,0,0,0]


def test_full_buffer_holds_word_until_ready():
    burst = ((1,9,0),(1,7,0),(1,5,0),(1,4,1),(1,3,1),(0,0,1),(0,0,1))
    _, values = op._bench('wb2axip','unit',[burst, ((0,0,0),)])
    assert values == [9,9,9,7,5,0,0,0]
