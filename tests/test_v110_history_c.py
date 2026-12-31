"""Offline checks for the V1.10 history C evaluator."""
from pathlib import Path

import pytest

try:
    from tools.v110 import history_c as u
except ModuleNotFoundError as error:
    if error.name != 'tools.v110':
        raise
    import history_c as u

from tools.v14r5.packet import packet


def test_frozen_selection(monkeypatch):
    inventory = u.cohort()
    assert len(inventory) == len({p['repo'].split('/')[0].casefold() for p in inventory.values()}) == 3
    assert all(p['kind'] == 'natural' and len(p['parent']) == len(p['fix']) == 40
               and p['parent'] != p['fix'] for p in inventory.values())
    monkeypatch.setattr(u, 'SELECTION', u.SELECTION + '\n')
    with pytest.raises(ValueError, match='selection drift'):
        u.cohort()


@pytest.mark.parametrize('failure', ['wrong parent', 'outside default first-parent'])
def test_reject_bad_lineage(tmp_path, monkeypatch, failure):
    def fake_git(repos, row, cmd, *args):
        if cmd == 'rev-parse' and failure != 'wrong parent':
            return row['parent'].encode()
        return b'invalid'

    monkeypatch.setattr(u, 'git_objects', fake_git)
    with pytest.raises(ValueError, match=failure):
        u.generate(tmp_path / 'repos', tmp_path / 'data')
    assert not (tmp_path / 'data' / 'ids.json').exists()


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


def test_packets_preserve_every_nominee_and_frozen_blob(dataset):
    inventory = u.cohort()
    assert u.read(dataset / 'ids.json') == list(inventory)
    assert u.read(dataset / 'export/projects.json') == inventory
    for key, row in inventory.items():
        root = dataset / key
        names = {Path(path).name for path in row['paths']}
        assert set(packet(root / 'public')) == {'bench.sv', 'case.json', *names}
        assert {p.name for p in (root / 'stress').iterdir()} == {'bench.sv', 'case.json'}
        for side, rev in [('public', 'parent'), ('private/rtl', 'fix')]:
            for path in row['paths']:
                assert (root / side / Path(path).name).read_bytes() == (row[rev] + ':' + path).encode()
        for p in (root / 'spec.md', root / 'public' / 'bench.sv'):
            assert all(value not in p.read_text() for value in (key, row['repo'], row['parent'], row['fix']))
        assert len({u.digest(root / split / 'bench.sv') for split in u.SPLITS}) == 3
        assert len({u.digest(root / split / 'case.json') for split in u.SPLITS}) == 3


@pytest.mark.parametrize('build', u.BUILDERS)
def test_clocked_scoreboards_have_distinct_dynamic_suites_and_control(build):
    payloads = []
    for n in range(3):
        top, outputs, bench, expected = build(n)
        ctop, cout, cbench, cexpected = build(n, control=True)
        assert (top, outputs) == (ctop, cout)
        assert len(expected) == len(cexpected) >= 200
        assert bench != cbench
        assert 'posedge' in bench or 'negedge' in bench
        assert len(set(expected)) > 1
        payloads.append(u.encoded(expected))
    assert len(set(payloads)) == len(payloads)
