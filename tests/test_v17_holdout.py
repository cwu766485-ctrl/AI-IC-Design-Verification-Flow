"""Independent V1.7 fixture controls. No solver or ranking modules."""

import pytest

from tools.v17 import holdout as h

PIN = '3174d64550a6af330daccf1994b3ab2687f91e9541f09d517a65e28527c2e180'


def test_holdout_freeze_precedes_simulation(tmp_path):
    base = tmp_path / 'new'
    h.lock(base)
    assert h.digest(base / 'lock.json') == PIN
    rows = h.read(base / 'lock.json')['rows']
    assert len(set(h.read(base / 'ids.json'))) == len(rows) == 32
    assert len({r['pair'] for r in rows}) == 16
    assert len({r['family'] for r in rows}) == 8
    assert not (base / 'manifest.json').exists()
    with pytest.raises(FileExistsError):
        h.lock(base)
    with pytest.raises(ValueError, match='wrong manifest'):
        h.precheck(base, '0' * 64, 1)
    (base / 'ids.json').write_text('[]')
    with pytest.raises(ValueError, match='ID set changed'):
        h.precheck(base, PIN, 1)


@pytest.mark.parametrize('family', h.DESIGNS)
def test_two_independent_connected_sites_per_scenario(tmp_path, family):
    mapping = h.aliases(family)
    inverse = {v:k for k,v in mapping.items()}
    assert len(inverse) == len(mapping)
    changed_lines = []
    for scenario in (0,1):
        sources = h.sources(family, scenario)
        clean, faulty = sources
        edits = [(i,j) for i,(old,new) in enumerate(zip(clean,faulty,strict=True))
                 for j,(a,b) in enumerate(zip(old.splitlines(),new.splitlines(),strict=True)) if a != b]
        assert [i for i,j in edits] == [1,2]
        changed_lines.append(edits)
        for design in sources:
            assert all(h.rename(h.rename(t, mapping), inverse)==t for t in design)
        named, anon = [h.create(tmp_path, family, scenario, a) for a in (False,True)]
        assert named['pair']==anon['pair'] and named['id']!=anon['id']
        u,v = (tmp_path / r['id'] for r in (named,anon))
        assert (u/'spec.md').read_bytes() == (v/'spec.md').read_bytes()
        for folder in (u,v):
            public = folder / 'public'
            files = h.read(public/'case.json')['files']
            assert set(h.packet(public)) == {'case.json','bench.sv',*files}
            assert len({h.digest(folder/k/'bench.sv') for k in h.SIDES})==3
        for side,size in zip(h.SIDES, (144,192,320), strict=True):
            ca,cb = (h.read(root/side/'case.json') for root in (u,v))
            assert ca['files'] != cb['files'] and ca['top'] != cb['top'] and ca['observe'] != cb['observe']
            assert ca['expected']==cb['expected'] and len(ca['expected'])==size
            assert all(0<=x<=65535 for x in ca['expected'])
    assert set(changed_lines[0]).isdisjoint(changed_lines[1])


def test_masked_fault_is_not_removed(tmp_path):
    row = h.create(tmp_path, 'contrast', 0, True)
    controls = h.inspect(tmp_path/row['id'])
    for measures in controls.values():
        assert measures['clean']['errors'] == 0
        assert all(measures[k]['errors']>0 for k in ('fault','only_a','only_b'))
        assert measures['fault']['digest']==measures['only_a']['digest']
        assert measures['fault']['digest']!=measures['only_b']['digest']
    with pytest.raises(ValueError,match='indistinguishable faults'):
        h.validate(controls)
