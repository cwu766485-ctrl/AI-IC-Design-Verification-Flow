"""Integrity and differential-control checks for the held-out injected challenge."""
from hashlib import sha256
import os
from pathlib import Path

import pytest

from tools.v14r2.isolation import read

from tools.v110.injection import (DESIGNS, SPLITS, generate, mutate, tree_hashes,
                                  upstream_blob, verify)

ROOT = Path(os.environ.get('AICFLOW_INJECTION_ROOT', Path(__file__).parent))

DATA = ROOT/'data'
FREEZE = ROOT/'freeze.json'


def test_frozen_members_and_exact_upstream_objects():
    verify(DATA, FREEZE)
    frozen = read(FREEZE)
    assert frozen['recipe'] == sha256(Path(__file__).with_name('injection.py').read_bytes()).hexdigest()
    assert frozen['pins'] == sha256((ROOT/'upstream/pins.json').read_bytes()).hexdigest()
    ids = read(DATA/'ids.json')
    pins = read(ROOT/'upstream/pins.json')
    meta = read(DATA/'export/projects.json')
    assert len(ids) == len(set(ids)) == len(DESIGNS) == 3
    assert set(ids) == set(meta)
    assert len({m['repo'].casefold().split('/')[0] for m in meta.values()}) == 3
    for uid, design in zip(ids, DESIGNS, strict=True):
        entry = meta[uid]
        assert entry['kind'] == 'injected-temporal'
        assert entry['cohort'] == 'post-freeze-alignment'
        assert entry['mutation'] == design.mutation
        original = (DATA/uid/'private/rtl'/design.source).read_bytes()
        mutated = (DATA/uid/'public'/design.source).read_bytes()
        assert upstream_blob(original) == entry['upstream_blob']
        assert mutated == mutate(original.decode(), design).encode()
        assert original != mutated
        license_content = (DATA/'export'/entry['license']).read_bytes()
        assert upstream_blob(license_content) == pins[design.license_file]['blob']
        for name in design.dependencies:
            stable = (DATA/uid/'private/rtl'/name).read_bytes()
            assert upstream_blob(stable) == pins[name]['blob']
            assert stable == (DATA/uid/'public'/name).read_bytes()


def test_split_controls_and_strict_precheck():
    checks = read(ROOT/'checks.json')
    assert set(checks) == set(read(DATA/'ids.json'))
    expected_rows = {f'{split}_{rev}' for split in SPLITS for rev in ('mutant', 'upstream')}
    for uid, item in checks.items():
        assert item['v16_precheck'] == 'PASS'
        assert set(item['splits']) == expected_rows
        distinct = set()
        for split in SPLITS:
            before = item['splits'][f'{split}_mutant']
            after = item['splits'][f'{split}_upstream']
            assert before['width'] == after['width']
            assert before['points'] == after['points']
            assert before['match_control'] and after['match_control']
            assert before['errors'] > 0 and after['errors'] == 0
            distinct.add(sha256((DATA/uid/split/'bench.sv').read_bytes()).hexdigest())
        assert len(distinct) == len(SPLITS)
        precheck = read(DATA/uid/'precheck.json')
        assert precheck['original_equal']
        assert precheck['mismatches'] == item['splits']['public_mutant']['errors']


def test_regeneration_reproduces_frozen_data(tmp_path):
    cohort = os.environ.get('AICFLOW_INJECTION_COHORTS')
    if not cohort:
        pytest.skip('set AICFLOW_INJECTION_COHORTS to the frozen published cohort manifest')
    manifest = Path(cohort)
    assert sha256(manifest.read_bytes()).hexdigest() == read(FREEZE)['cohorts_sha256']
    rebuilt = tmp_path/'rebuilt'
    generate(ROOT/'upstream', rebuilt, manifest)
    assert tree_hashes(rebuilt) == tree_hashes(DATA)
