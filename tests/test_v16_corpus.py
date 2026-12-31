"""No trained predictor or held-out scores are consulted in these checks."""
import json

import pytest

from tools.v16 import corpus as c
from tools.v16.corpus_audit import read_record, verify


def test_disjoint_lineages_and_frozen_split():
    parts = c.partitions()
    assert {k: len(v) for k, v in parts.items()} == {'train': 18, 'validation': 6, 'test': 6}
    assert len(set(sum(parts.values(), []))) == 30
    assert len({c.stimulus(name)[-1] for name in parts['train']}) == 18
    assert c.PER_FAMILY * len(c.DESIGNS) >= 1000


def test_mutations_cover_writers_and_preserve_every_other_line():
    for family in c.partitions()['train']:
        rows = c.equations(family)
        clean = c.emit(rows).splitlines()
        variants = c.mutations(family, rows)
        assert variants == c.mutations(family, rows)
        assert len(variants) == len({c.emit(m) for m,_ in variants}) == c.CANDIDATES
        assert {info['target'] for _,info in variants} == {row[0] for row in rows}
        for mutant, edit in variants:
            changed = c.emit(mutant).splitlines()
            assert [i for i, (a,b) in enumerate(zip(clean, changed, strict=True), 1)
                    if a != b] == [edit['line']]


def test_aliases_are_bijective_and_preserve_literals():
    family = 'permutation_network'
    rows = c.equations(family)
    alias = c.aliases(family, rows)
    plain = c.emit(rows)
    anon = c.rename(plain, alias)
    assert len(alias) == len(set(alias.values()))
    assert "8'haa" in anon and 'data_a' not in anon
    assert c.rename(anon, {v:k for k,v in alias.items()}) == plain


def test_checkpoint_is_before_accept_edge():
    rows = [('hold_reg', '<-', 'data_a + hold_reg'), ('response', '=', 'hold_reg ^ data_b')]
    vectors = [(1, 2, 3, 4), (5, 6, 7, 8)]
    assert c.simulate(rows, [c.emit(rows)], vectors, {}) == [[bytes([0,2]), bytes([1,7])]]


def test_full_training_family_uses_separate_oracle_and_real_renamed_replay(tmp_path):
    for name in ('oracle', 'public', 'audit'):
        (tmp_path/name).mkdir()
    samples, receipt = c.family_batch(('symmetric_fir', tmp_path))
    assert receipt['counts']['accepted'] == c.PER_FAMILY
    assert receipt['mutated_sites'] >= 8
    assert sum(receipt['counts'].values()) == c.CANDIDATES
    observed = set()
    for a, b in zip(samples[::2], samples[1::2], strict=True):
        assert a['pair'] == b['pair'] and a['id'] != b['id']
        pair = []
        for record in (a, b):
            p = read_record(tmp_path/'public'/(record['id']+'.json'), record['public_sha'])
            o = read_record(tmp_path/'oracle'/(record['id']+'.json'), record['oracle_sha'])
            assert set(p) == {'rtl', 'case', 'trace'}
            assert set(p['trace']) == {'probes', 'values', 'width', 'pins', 'dependencies'}
            assert p['trace']['values'][o['first']] != p['case']['expected'][o['first']]
            assert o['target'] in p['trace']['probes'][0]
            assert o['target'] in p['rtl'].splitlines()[o['line']-1]
            assert min(o['changed']) <= o['first']
            pair.append(p)
        assert pair[0]['rtl'] != pair[1]['rtl']
        assert pair[0]['trace']['values'] == pair[1]['trace']['values']
        observed.add(tuple(pair[0]['trace']['values']))
    assert len(observed) == c.PER_FAMILY


def test_reject_changed_or_overwritten_record(tmp_path):
    where = tmp_path/'manifest.json'
    fingerprint = c.save(where, {'x': 1})
    with pytest.raises(FileExistsError):
        c.save(where, {'x': 2})
    where.write_text(json.dumps({'x': 5}))
    with pytest.raises(ValueError, match='fingerprint'):
        verify(tmp_path, fingerprint)
