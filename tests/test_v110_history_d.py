"""Offline checks for the V1.10 public-history D evaluator."""
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.v14r5.packet import packet

try:
    from tools.v110 import history_d as h
except ModuleNotFoundError as error:
    if error.name != 'tools.v110':
        raise
    import history_d as h


PINNED_INVENTORY = '072e16ca96d10c4c43c392ffe295682b0497286dcd9a2c4d11ef2aac9ac29f67'
SPLIT_SIGNATURES = (
    '6816eee60b665634a8528c944c378e7b7a1c4d13dbc5c04f34d7905392ad077f',
    '432fe15144996065d6613ee52c933ef1d3ad5d13b673879799d1caa14a65f53f',
    '9c04d19eb0dea3c8e0ae59d6cf25854f6206aff04b939a2dbbffbfbc19fedb24',
)


def test_inventory_seal(monkeypatch):
    inventory = h.cohort()
    assert len(inventory) == 3
    assert sha256(h.encoded(inventory)).hexdigest() == PINNED_INVENTORY
    assert len({entry['repo'].split('/')[0].casefold() for entry in inventory.values()}) == 3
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
    assert len(controls) == 3
    for rows in controls.values():
        assert len(rows) == 6
        for split in h.SPLITS:
            bad_rev = 'original' if condition == 'original_clean' else 'fixed'
            assert 'failure' in rows[f'{split}_{bad_rev}']


def test_compatibility_rewrites_only_the_common_output_spelling():
    line = b'output [15:0] value = counter_q;'
    assert h.timer_compatibility(b'first\n' + line + b'\nlast') == (
        b'first\noutput [15:0] value;\n\tassign value = counter_q;\nlast')
    with pytest.raises(ValueError, match='spelling drift'):
        h.timer_compatibility(line + line)
    with pytest.raises(ValueError, match='spelling drift'):
        h.timer_compatibility(b'absent')


def test_spi_alternates_different_transaction_lengths():
    for n in range(3):
        _, _, _, values = h.spi(n)
        incoming = (4, 5, 7)[n]
        done = [v for v in values if v >> (incoming+3)]
        received = [v & ((1 << incoming)-1) for v in done]
        assert len(done) == (5, 10, 18)[n]
        assert received == [((1 << incoming)-1) if j % 2 == 0 else 0 for j in range(len(done))]
