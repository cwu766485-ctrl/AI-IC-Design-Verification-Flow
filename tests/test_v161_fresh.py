"""Offline fixture integrity. No external repo, process or reference patch needed."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from tools.v14r2.spectrum import encoded
from tools.v161 import fresh


DOCS = Path(__file__).resolve().parents[1]/'docs'
SHAPES = [
    ((48,5),(96,8)),
    ((20,5),(33,9)),
    ((24,18),(48,16)),
    ((32,18),(64,18)),
    ((51,3),(258,3)),
]
# SHA256 of canonical input metadata followed by the independent testbench.
FIXTURES = [
    ('89c0b1c3be244ec1f098960d02e050ed4b22c78501f6c86d00d4c2452aba56f9',
     '6bd8743ad14246b5281ba6e4907aa19d8a65817488bb9f803f3fe881c55597c6'),
    ('588c8c1fd4f4d98b207bc2609d012062db6bf1feffb09683b951d55c4b6f1dce',
     'c1e45208dcbdfc8061b4273640af3896d94b1b79591e02e3d50f5bc9734be565'),
    ('f1321db4558d8bcaaf63e36df46327f94a5ff5036cc3442ea818000835877ac4',
     '558cc6abe38c7dd2469399ec551210f68bde0708d68302a83a8c3ed94999cc25'),
    ('f6fc4b10601866ac458bd0421a0c7c7a20ea7c91afa0131621b9432bd30f0a70',
     '72b00191820ed14086a03081cdd50ee40380a00977eb36bf3f807d3d8e4a7c2a'),
    ('4af9b4f0de68bc589a8d2b2bb30d59a1415e5a2e63379f8342919d1c64c9ae07',
     '466eb0e12b39473ca82c31ff83f94ccd4ad93fa0e42a889761e85f3e83afd276'),
]


def test_new_cohort_is_fixed_and_separate():
    protocol=json.loads((DOCS/'v1.6.1/protocol.json').read_bytes())
    assert protocol['sources']==[repo+'@'+fix for repo,fix,_ in fresh.CASES]
    assert fresh.PRIMARY==('1','2','4')
    assert len({fresh.CASES[int(n)-1][0].split('/')[0] for n in fresh.PRIMARY})==3
    prior=set()
    for folder in ('v1.4/r5','v1.4/r6','v1.6/trial'):
        prior.update(v['repo'] for v in json.loads((DOCS/folder/'projects.json').read_bytes()).values())
    assert not prior.intersection(repo for repo,_,_ in fresh.CASES)


@pytest.mark.parametrize('i', range(1,6))
def test_unseen_stimuli_are_bound_and_independent(i):
    repo,fix,paths=fresh.CASES[i-1]
    variants=[]
    for extra in (False,True):
        top,outputs,bench,expected=fresh.stimuli(i,extra)
        assert fresh.stimuli(i,extra)==(top,outputs,bench,expected)
        assert repo not in bench and fix not in bench and 'dut.' not in bench
        assert fresh.OBS in bench
        n,bits=SHAPES[i-1][extra]
        assert len(expected)==n and all(type(x) is int and 0<=x<2**bits for x in expected)
        case=dict(files=[Path(p).name for p in paths],top=top,
                  outputs=outputs,observe=outputs[0],expected=expected)
        assert sha256(encoded(case)+bench.encode()).hexdigest()==FIXTURES[i-1][extra]
        variants.append(bench)
    assert variants[0]!=variants[1]


def test_metadata_and_reference_stay_out_of_public(tmp_path,monkeypatch):
    def git(args):
        assert args[:3]==['git','--no-replace-objects','-C']
        if args[-2]=='rev-parse':
            return ('a'*40 if args[-1].endswith('^1') else args[-1]).encode()
        return b'parent' if args[-1].startswith('a'*40+':') else b'reference'
    monkeypatch.setattr(fresh.subprocess,'check_output',git)
    out=tmp_path/'generated'
    fresh.generate(tmp_path,out)
    for i,(repo,fix,paths) in enumerate(fresh.CASES,1):
        pub=out/str(i)/'public'
        files=[Path(p).name for p in paths]
        assert {p.name for p in pub.iterdir()}=={'bench.sv','case.json',*files}
        assert all((pub/f).read_bytes()==b'parent' for f in files)
        assert all((out/str(i)/'private/rtl'/f).read_bytes()==b'reference' for f in files)
        for p in pub.iterdir():
            assert all(s not in p.read_text() for s in (repo,fix,'reference'))
    with pytest.raises(FileExistsError):
        fresh.generate(tmp_path,out)


def test_unresolved_revision_is_rejected(tmp_path,monkeypatch):
    monkeypatch.setattr(fresh.subprocess,'check_output',lambda cmd:b'1'*40)
    with pytest.raises(ValueError,match='revision drift'):
        fresh.generate(tmp_path,tmp_path/'invalid')
