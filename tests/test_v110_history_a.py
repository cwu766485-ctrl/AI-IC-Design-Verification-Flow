"""Offline checks for the locked V1.10 history A evaluator."""
from hashlib import sha256
from pathlib import Path

import pytest

try:
    from tools.v110 import history_a as u
except ModuleNotFoundError as error:
    if error.name != 'tools.v110':
        raise
    import history_a as u

from tools.v14r5.packet import packet


def test_fixed_history_manifest(monkeypatch):
    cases = u.cohort()
    assert len(cases) == len({r['repo'].split('/')[0].casefold() for r in cases.values()}) == 4
    assert all(len(k) == 16 and r['kind'] == 'natural' and r['parent'] != r['fix']
               for k, r in cases.items())
    assert all(len(r['parent']) == len(r['fix']) == 40 for r in cases.values())
    assert sha256(u.SELECTION.encode()).hexdigest() == u.SEAL
    monkeypatch.setattr(u, 'SELECTION', u.SELECTION + '\n')
    with pytest.raises(ValueError, match='selection drift'):
        u.cohort()


def test_reject_mismatched_parent(tmp_path, monkeypatch):
    monkeypatch.setattr(u, 'git_objects', lambda *args: b'wrong\n')
    with pytest.raises(ValueError, match='wrong parent'):
        u.generate(tmp_path / 'repos', tmp_path / 'data')
    assert not (tmp_path / 'data' / 'ids.json').exists()


def test_reject_non_first_parent_history(tmp_path, monkeypatch):
    def fake_git(repos, row, command, query, *args):
        return (row['parent'] if command == 'rev-parse' else row['parent'] + '\n').encode()

    monkeypatch.setattr(u, 'git_objects', fake_git)
    with pytest.raises(ValueError, match='outside default first-parent'):
        u.generate(tmp_path / 'repos', tmp_path / 'data')


@pytest.fixture
def dataset(tmp_path, monkeypatch):
    def fake_git(repos, row, command, query, *args):
        if command == 'rev-parse':
            assert query == row['fix'] + '^1'
            return row['parent'].encode()
        if command == 'rev-list':
            assert (query, *args) == ('--first-parent', 'HEAD')
            return (row['fix'] + '\n' + row['parent']).encode()
        assert (command, query) == ('cat-file', 'blob')
        rev, path = args[0].split(':')
        assert path in row['paths'] and rev in (row['parent'], row['fix'])
        return (rev + ':' + path).encode()

    monkeypatch.setattr(u, 'git_objects', fake_git)
    out = tmp_path / 'data'
    u.generate(tmp_path / 'repos', out)
    return out


def test_packets_are_byte_preserving_and_do_not_expose_private_benches(dataset):
    inventory = u.cohort()
    assert u.read(dataset / 'ids.json') == list(inventory)
    assert u.read(dataset / 'export/projects.json') == inventory
    for key, row in inventory.items():
        root = dataset / key
        assert set(packet(root / 'public')) == {'bench.sv', 'case.json', *map(lambda x: Path(x).name, row['paths'])}
        assert {p.name for p in (root / 'stress').iterdir()} == {'bench.sv', 'case.json'}
        for path in row['paths']:
            name = Path(path).name
            assert (root / 'public' / name).read_bytes() == (row['parent'] + ':' + path).encode()
            assert (root / 'private' / 'rtl' / name).read_bytes() == (row['fix'] + ':' + path).encode()
        for p in (root / 'spec.md', root / 'public' / 'bench.sv'):
            assert all(value not in p.read_text() for value in (key, row['repo'], row['parent'], row['fix']))
        assert len({u.digest(root / s / 'bench.sv') for s in u.SPLITS}) == 3
        assert len({u.digest(root / s / 'case.json') for s in u.SPLITS}) == 3


@pytest.mark.parametrize('build,counts', [
    (u.dma, [69, 128, 272]), (u.raster, [70, 204, 555]),
    (u.ddr, [50, 109, 255]), (u.frames, [35, 92, 197]),
])
def test_distinct_stimuli_and_control(build, counts):
    for n, count in enumerate(counts):
        top, outputs, bench, expected = build(n)
        control_top, control_outputs, control_bench, control_expected = build(n, control=True)
        assert (top, outputs) == (control_top, control_outputs)
        assert len(expected) == count
        assert bench != control_bench
        assert expected != control_expected
        assert all(value >= 0 for value in expected)
