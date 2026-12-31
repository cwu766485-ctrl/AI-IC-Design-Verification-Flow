"""Frozen data integrity and independent qualification receipts."""
from hashlib import sha256

from tools.v14r2.isolation import read
from tools.v110.phase_challenge import CASES, CLASS, SPLITS, blob, hashes, mutate
import os
from pathlib import Path

ROOT = Path(os.environ.get('AICFLOW_PHASE_ROOT', Path(__file__).parent))


def test_positive_control_is_frozen_and_disjoint():
    frozen = read(ROOT/'freeze.json')
    assert hashes(ROOT/'data') == frozen['files']
    assert hashes(ROOT/'upstream') == frozen['upstream']
    assert sha256(Path(__file__).with_name('phase_challenge.py').read_bytes()).hexdigest() == frozen['recipe']
    data = ROOT/'data'
    ids = read(data/'ids.json')
    projects = read(data/'export/projects.json')
    assert len(ids) == len(set(ids)) == len(CASES) == 4
    assert set(ids) == set(projects)
    assert len({p['repo'].casefold().split('/')[0] for p in projects.values()}) == 4
    assert len({p['domain'] for p in projects.values()}) == 4
    for uid, (case, _) in zip(ids, CASES, strict=True):
        row = projects[uid]
        assert row['kind'] == 'injected-positive-control'
        assert row['mutation'] == CLASS
        assert row['cohort'] == 'separate-phase-positive-control'
        source = (data/uid/'private/rtl'/case.file).read_bytes()
        mutant = (data/uid/'public'/case.file).read_bytes()
        assert blob(source) == row['blob']
        assert mutate(source.decode(row['upstream_encoding']),case).encode() == mutant
        assert source != mutant
        assert len(list((data/uid/'private/rtl').iterdir())) == 1
        assert (data/'export'/row['license']).is_file()


def test_all_split_controls_and_strict_checks():
    checks = read(ROOT/'checks/checks.json')
    assert set(checks) == set(read(ROOT/'data/ids.json'))
    for uid, result in checks.items():
        assert result['v16'] == 'PASS'
        assert len(result['splits']) == 2*len(SPLITS)
        for split in SPLITS:
            mutant=result['splits'][split+'_mutant']
            clean=result['splits'][split+'_upstream']
            assert mutant['discriminates'] and clean['discriminates']
            assert mutant['width']==clean['width']
            assert mutant['points']==clean['points']
            assert mutant['errors']>0 and clean['errors']==0
        strict=read(ROOT/'checks'/uid/'precheck.json')
        assert strict['modules'] == 1
        assert strict['original_equal']
        assert strict['mismatches'] == result['splits']['public_mutant']['errors']
