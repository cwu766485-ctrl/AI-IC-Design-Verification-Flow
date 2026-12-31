"""Offline checks for the V1.10 public-history B evaluator."""
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.v14r5.packet import packet

try:
    from tools.v110 import history_b as h
except ModuleNotFoundError as error:
    if error.name != 'tools.v110':
        raise
    import history_b as h


PINNED_INVENTORY = 'ff1f1dd1f500bd30d8f35417c637b11412afa0de7b95c08d7c46efcad783529b'
SPLIT_SIGNATURES = (
    'a51de722406cf5bc63063d6bc6fdc4802398b679ac469a01d6148ce31be70765',
    '9262b422bdcde528a9ee026fcf05a98cf9f990145fb181b08a82c7f609e78f66',
    'ffc223e151b64e83f932410e3b58540d010a3cb618a8708b32bb42b8a418c6c0',
    '9e50859e411310d9de3079aae52963a58026b8b12019077b71a09139092716ea',
)


def test_inventory_seal(monkeypatch):
    inventory = h.cohort()
    assert len(inventory) == 4
    assert sha256(h.encoded(inventory)).hexdigest() == PINNED_INVENTORY
    assert len({entry['repo'].split('/')[0].casefold() for entry in inventory.values()}) == 4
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
    assert len(controls) == 4
    for rows in controls.values():
        assert len(rows) == 6
        for split in h.SPLITS:
            bad_rev = 'original' if condition == 'original_clean' else 'fixed'
            assert 'failure' in rows[f'{split}_{bad_rev}']


def test_spi_checks_version_retention_across_retries():
    for split in range(3):
        _, _, _, expected = h.sd_card(split)
        frames = [value for value in expected if value >> 48 == 0]
        hcs = [(value >> 38) & 1 for value in frames if value >> 40 == 0x69]
        assert {0, 1} == set(hcs)
        assert any(a == b for a, b in zip(hcs, hcs[1:]))
