"""Self-contained checks of the history adapter. No upstream files or network needed."""
from hashlib import sha256
import re

import pytest

from tools.v14r3 import history


@pytest.mark.parametrize('top', ['axis_fifo','picorv32'])
def test_parent_and_fix_content_pins(tmp_path, monkeypatch, top):
    monkeypatch.setenv('AICFLOW_R3_HISTORY', str(tmp_path))
    repo, rel, parent, old_sha, fix, new_sha = history.PINS[top]
    assert parent!=fix and old_sha!=new_sha
    assert all(re.fullmatch('[0-9a-f]{40}', rev) for rev in (parent,fix))
    assert all(re.fullmatch('[0-9a-f]{64}', h) for h in (old_sha,new_sha))
    for rev, fixed in [(parent,False),(fix,True)]:
        (tmp_path/(rev+'.v')).write_bytes(b'changed')
        with pytest.raises(ValueError, match='digest'):
            history.original(top,fixed)
    monkeypatch.setitem(history.PINS, top,
                        (repo,rel,parent,sha256(b'changed').hexdigest(),fix,new_sha))
    assert history.original(top,False)=='changed'
    with pytest.raises(ValueError, match='digest'):
        history.original(top,True)


def test_fifo_stimulus_partition_and_observation():
    groups = []
    for hidden in (False,True):
        bench, expected = history._fifo(hidden)
        tags = [int(x) for x in re.findall("tag = 4'd([0-9]+); last = 1;",bench)]
        assert len(set(tags))==len(expected)==8
        assert expected==[int(bool(tag&4)) for tag in tags]
        assert bench.count('$display(')==len(tags)
        groups.append(set(tags))
    assert groups[0].isdisjoint(groups[1])
    assert set.union(*groups)==set(range(16))


def test_cpu_independent_programs_cover_all_shift_immediates():
    groups = []
    for hidden in (False,True):
        bench, expected = history._cpu(hidden)
        programs = re.findall("first = 32'h([0-9a-f]+); second = 32'h([0-9a-f]+);",bench)
        assert len(programs)==len(expected)==16
        amounts = []
        for (first,second), result in zip(programs,expected,strict=True):
            add, shift = int(first,16), int(second,16)
            assert add & 0xfffff == 0x93
            assert shift & 0xfe0fffff == 0x9113
            amounts.append(shift>>20)
            assert result == (add>>20)*2**amounts[-1] % 2**32
        assert bench.count('$display(')==len(amounts)
        groups.append(set(amounts))
    assert groups[0].isdisjoint(groups[1])
    assert set.union(*groups)==set(range(32))


def test_wrapper_rejects_invalid_config():
    with pytest.raises(ValueError, match='parameter drift'):
        history._adapt('axis_fifo','module m; endmodule',False)


def test_reject_unrelated_second_edit(monkeypatch):
    monkeypatch.setattr(history,'original',
                        lambda top,fixed:'a\nb\n' if fixed else 'c\nd\n')
    monkeypatch.setattr(history,'_adapt',lambda top,source,fixed:source)
    with pytest.raises(ValueError,match='one differing line'):
        list(history.cases())
