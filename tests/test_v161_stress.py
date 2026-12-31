"""Fixture contract checks; no policy, learned model, or old answers are opened."""

import pytest

from tools.v14r2.isolation import read
from tools.v14r5.packet import packet
from tools.v161 import stress


@pytest.mark.parametrize('family',stress.DESIGNS)
def test_stress_rows_are_single_site_pairs(tmp_path,family):
    rows=[stress.create(tmp_path,family,k,anon) for k in range(4) for anon in (False,True)]
    assert len({r['id'] for r in rows})==8
    assert len({r['pair'] for r in rows})==4
    assert len({r['line'] for r in rows})==4
    for a,b in zip(rows[::2],rows[1::2],strict=True):
        assert a['pair']==b['pair'] and a['variant']!=b['variant']
        p,q=(tmp_path/r['id'] for r in (a,b))
        assert (p/'spec.md').read_bytes()==(q/'spec.md').read_bytes()
        for side in ('public','private'):
            ca,cb=(read(path/side/'case.json') for path in (p,q))
            assert ca['expected']==cb['expected'] and len(ca['expected'])==160
            assert ca['files']!=cb['files'] and ca['top']!=cb['top'] and ca['observe']!=cb['observe']
            assert all(0<=x<256 for x in ca['expected'])
        for r in (a,b):
            root=tmp_path/r['id']
            candidate=root/'public'
            files=read(candidate/'case.json')['files']
            assert set(packet(candidate))=={'case.json','bench.sv',*files}
            assert (candidate/'bench.sv').read_bytes()!=(root/'private/bench.sv').read_bytes()
            diff=[]
            for name in files:
                old=(candidate/name).read_text().splitlines()
                new=(root/'private/rtl'/name).read_text().splitlines()
                diff.extend((name,k) for k,(x,y) in enumerate(zip(old,new,strict=True),1) if x!=y)
            assert diff==[(r['file'],r['line'])]


def test_parameters_and_aliases():
    for i,family in enumerate(stress.DESIGNS):
        clean,mutant,_=stress.rtl(family,0)
        assert (sum(len(v.encode()) for v in mutant)>18000)==(i%2==1)
        mapping=stress.aliases(''.join(clean),family)
        inverse={v:k for k,v in mapping.items()}
        assert len(inverse)==len(mapping)
        for text in clean+mutant:
            assert stress.rename(stress.rename(text,mapping),inverse)==text
    with pytest.raises(ValueError):
        stress.rtl('raster',4)


def test_sparse_failure_confirmed_in_both_runs(tmp_path):
    item=stress.create(tmp_path,'debouncer',3,True)
    rec=stress.inspect(tmp_path/item['id'])
    for side in ('public','private'):
        assert rec[side]['fault']['errors']==1
        assert rec[side]['clean']['errors']==0


def test_wrong_oracle_rejected(tmp_path):
    item=stress.create(tmp_path,'event_capture',0,False)
    root=tmp_path/item['id']
    case=root/'public/case.json'
    data=read(case)
    data['expected'][0]^=1
    case.write_bytes(stress.encoded(data))
    with pytest.raises(ValueError,match='non-discriminating'):
        stress.inspect(root)
