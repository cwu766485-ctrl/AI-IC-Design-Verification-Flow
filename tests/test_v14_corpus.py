"""No ranking or held-out simulation is necessary for these checks."""
import copy
import json
from itertools import combinations
from pathlib import Path
import re
import shutil

import pytest

from runtime.hardware_debug import HardwareDebug
from tools.v13.monitor import bind
from tools.v14 import corpus, corpus_verify


def test_registered_disjoint_groups_and_opaque_ids():
    plan = corpus.PLAN
    assert list(map(len, plan['order'].values())) == [6, 2, 4]
    assert set(plan['domains'].values()) == {'control', 'storage', 'datapath', 'interconnect'}
    schedules = [corpus_verify.schedule(split) for split in plan['order']]
    assert [len(s) for s in schedules] == [120, 40, 80]
    for left, right in combinations(schedules, 2):
        assert left.keys().isdisjoint(right)
        assert {row[0] for row in left.values()}.isdisjoint(row[0] for row in right.values())
    assert all(re.fullmatch('[0-9a-f]{24}', n) for schedule in schedules for n in schedule)
    stats = corpus_verify.source_groups()
    assert stats['comparisons'] == 66
    assert max(stats['max_syntax'], stats['max_elaborated']) < 0.70


def test_duplicated_template_fails_closed(monkeypatch):
    original = corpus.CORES['dispatch']
    monkeypatch.setitem(corpus.CORES, 'mac', original.replace('pc', 'other_pc'))
    with pytest.raises(ValueError, match='near-duplicate'):
        corpus.audit()


def test_ten_separate_sites_per_template():
    for core in corpus.CORES.values():
        assert sum(bool(corpus.CHOICE.search(line)) for line in core.splitlines()) == 10
        assert len(corpus.CHOICE.findall(core)) == 10


@pytest.mark.parametrize('family', corpus.PLAN['order']['train'])
def test_single_site_and_bijective_token_renaming(family):
    targets = set()
    for site in corpus.PLAN['sites']:
        plain = corpus.circuit(family, site, False)
        renamed = corpus.circuit(family, site, True)
        targets.add(plain[3])
        assert plain[3] == renamed[3]
        for rtl, corrected, tb, target, top, seed in (plain, renamed):
            assert [i for i, (left, right) in enumerate(zip(
                rtl.splitlines(), corrected.splitlines(), strict=True), 1) if left != right] == [target]
            assert '«' not in rtl + corrected and '¦' not in rtl + corrected
            assert top in tb and seed in tb
        mapping = {}
        for original, replacement in zip(plain[:3], renamed[:3]):
            before, after = map(corpus._identifiers, [original, replacement])
            for (_, name), (_, alias) in zip(before, after, strict=True):
                assert name != alias and mapping.setdefault(name, alias) == alias
            assert corpus._rename(original, mapping) == replacement
        assert len(mapping) == len(set(mapping.values()))
    assert len(targets) == 10


def test_refuse_reuse_and_wrong_split(tmp_path):
    with pytest.raises(FileExistsError):
        corpus.generate(tmp_path, 'train')
    with pytest.raises(ValueError, match='unregistered'):
        corpus_verify.schedule('other')


@pytest.mark.parametrize('variant,site', [('renamed', 1), ('plain', 0)])
@pytest.mark.skipif(not (shutil.which('iverilog') and shutil.which('vvp')), reason='requires Icarus')
def test_wave_only_from_public_rtl_and_no_label_reassignment(tmp_path, variant, site):
    (tmp_path/'waves').mkdir()
    spec = ('mac', site, variant)
    key = next(n for n, row in corpus_verify.schedule('train').items() if row == spec)
    _, label, receipt = corpus._make((tmp_path, 'train', key, *spec))
    assert receipt['valid']
    corpus_verify._check_case(tmp_path, key, spec, label, 'train')
    packet = tmp_path/'public'/key
    monitor = bind(HardwareDebug(packet, json.loads((packet/'config.json').read_text())), alpha=True)
    assert monitor[1]['protocol'] == label['protocol']
    assert {p.name for p in packet.iterdir()} == {'config.json', 'source', 'challenge.json', 'failure.log'}
    for field, value in [('family', 'other'), ('target', 1), ('split', 'validation')]:
        forged = copy.copy(label)
        forged[field] = value
        with pytest.raises(ValueError, match='provenance'):
            corpus_verify._check_case(tmp_path, key, spec, forged, 'train')
    path = tmp_path/'waves'/f'{key}.vcd'
    path.write_bytes(path.read_bytes() + b'#431\n')
    with pytest.raises(ValueError, match='wave replay drift'):
        corpus_verify._check_case(tmp_path, key, spec, label, 'train')
