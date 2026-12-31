"""Offline checks for the V1.10 public-history F evaluator."""
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.v14r5.packet import packet

try:
    from tools.v110 import history_f as h
except ModuleNotFoundError as error:
    if error.name != 'tools.v110':
        raise
    import history_f as h


PINNED_INVENTORY = 'ba98abad9a12a0abaaa2f917eeb31c0c5b57a043217f146efe7a7df9ec30ae5a'
SPLIT_SIGNATURES = (
    '925c49ae27637b330717df7382c1bd0513e1da1dcd6d740c3e8e22a784ad6ba3',
    '55250ef94f83b9f34250075a0fd16c2d42e7cd19627b2891f31f4d1f702144fe',
)


def test_inventory_seal(monkeypatch):
    inventory = h.cohort()
    assert len(inventory) == 2
    assert sha256(h.encoded(inventory)).hexdigest() == PINNED_INVENTORY
    assert len({entry['repo'].split('/')[0].casefold() for entry in inventory.values()}) == 2
    assert all('n' <= entry['repo'][0].casefold() <= 'z' for entry in inventory.values())
    assert all(entry['parent'] != entry['fix'] for entry in inventory.values())
    monkeypatch.setattr(h, 'SELECTION', h.SELECTION.rstrip())
    with pytest.raises(ValueError, match='selection drift'):
        h.cohort()


def test_incorrect_first_parent_cannot_export(tmp_path, monkeypatch):
    monkeypatch.setattr(h, 'subprocess', SimpleNamespace(check_output=lambda _: b'incorrect\n'))
    with pytest.raises(ValueError, match='first parent'):
        h.generate(tmp_path / 'repos', tmp_path / 'data')
    assert not (tmp_path / 'data' / 'ids.json').exists()


@pytest.fixture
def git_reader(tmp_path, monkeypatch):
    repos = tmp_path / 'repos'
    by_repo = {str(repos / entry['repo']): entry for entry in h.cohort().values()}

    def read_git(cmd):
        assert cmd[:5] == ['git','--no-replace-objects','-c','protocol.allow=never','-C']
        entry = by_repo[cmd[5]]
        if cmd[7] == entry['fix']+'^1':
            return entry['parent'].encode()
        rev_path = cmd[-1]
        rev, path = rev_path.split(':')
        assert rev in (entry['parent'], entry['fix']) and path in entry['paths']
        if cmd[6:8] == ['cat-file', 'blob']:
            return rev_path.encode()
        assert cmd[6] == 'rev-parse'
        return h._git_blob_id(rev_path.encode()).encode()

    monkeypatch.setattr(h, 'subprocess', SimpleNamespace(check_output=read_git))
    return repos


@pytest.fixture
def dataset(tmp_path, git_reader):
    out = tmp_path / 'data'
    h.generate(git_reader, out)
    return out


def test_corrupted_git_blob_cannot_export(tmp_path, git_reader, monkeypatch):
    prior = h.subprocess.check_output

    def corrupted(cmd):
        data = prior(cmd)
        return data + b'\n' if cmd[6:8] == ['cat-file', 'blob'] else data

    monkeypatch.setattr(h.subprocess, 'check_output', corrupted)
    with pytest.raises(ValueError, match='blob identity'):
        h.generate(git_reader, tmp_path / 'data')
    assert not (tmp_path / 'data/ids.json').exists()


def test_public_packet_and_split_signatures(dataset):
    inventory = h.cohort()
    assert h.read(dataset / 'ids.json') == list(inventory)
    assert h.read(dataset / 'export/projects.json') == inventory
    for index, (uid, entry) in enumerate(inventory.items()):
        root = dataset / uid
        basenames = {Path(path).name for path in entry['paths']}
        assert set(packet(root / 'public')) == basenames | {'bench.sv', 'case.json'}
        assert {name.name for name in (root / 'private/rtl').iterdir()} == basenames
        for path in entry['paths']:
            for side, rev in [('public', 'parent'), ('private/rtl', 'fix')]:
                assert (root / side / Path(path).name).read_bytes() == f'{entry[rev]}:{path}'.encode()
        signatures = []
        for split in h.SPLITS:
            bench = (root / split / 'bench.sv').read_text()
            for value in (uid, entry['repo'], entry['parent'], entry['fix']):
                assert value not in bench
                assert value not in (root / 'spec.md').read_text()
            assert h.OBS in bench
            signatures.append([sha256((root / split / name).read_bytes()).hexdigest()
                               for name in ('bench.sv', 'case.json')])
        assert len({tuple(sig) for sig in signatures}) == 3
        assert sha256(h.encoded(signatures)).hexdigest() == SPLIT_SIGNATURES[index]


@pytest.mark.parametrize('condition', ['original_clean','fixed_bad','width_drift'])
def test_save_failures_and_check_every_packet(dataset, monkeypatch, condition):
    def measure(folder):
        case = h.read(folder / 'case.json')
        raw = (folder / case['files'][0]).read_text()
        entry = next(p for p in h.cohort().values() if raw.startswith((p['parent'], p['fix'])))
        original = raw.startswith(entry['parent'])
        expected = case['expected'][:]
        if (original and condition != 'original_clean') or (not original and condition == 'fixed_bad'):
            expected[-1] ^= 1
        return expected, 80 + int(original and condition == 'width_drift')

    monkeypatch.setattr(h, 'measure', measure)
    controls = h.preflight(dataset)
    assert len(controls) == 2
    for rows in controls.values():
        assert len(rows) == 6
        for split in h.SPLITS:
            bad_rev = 'original' if condition == 'original_clean' else 'fixed'
            assert 'failure' in rows[f'{split}_{bad_rev}']


@pytest.mark.parametrize('split', range(3))
def test_tx_accepts_start_and_keeps_framing(split):
    _, _, _, expected = h.uart_start(split)
    divisor = (4, 7, 9)[split]
    assert expected[0] == 3
    assert expected[1:4] == [1, 1, 1]
    assert expected[4:4+divisor] == [0]*divisor
    assert expected[4+9*divisor:4+10*divisor] == [1]*divisor
    assert expected[4+10*divisor] == 3


@pytest.mark.parametrize('split', range(3))
def test_scope_sees_reset_after_setting_arm(split):
    _, _, _, expected = h.scope_reset(split)
    assert expected[:6] == [0, 9, 8, 10, 0, 9]
