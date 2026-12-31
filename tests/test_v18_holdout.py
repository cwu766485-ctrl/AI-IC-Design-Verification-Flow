"""Offline invariants for the frozen data generator. No solver or labels as input."""
from copy import deepcopy

import pytest

from tools.v18 import holdout as h
from tools.v14r5.brief import bind


PIN = '725009e3de61a944d9c35dfce77ce98848181dbd7c46768cf4a6e98602c210a1'


@pytest.mark.parametrize('family', h.DESIGNS)
def test_site_count_and_alias_bijection(family):
    mapping = h.aliases(family)
    inverse = {value: name for name, value in mapping.items()}
    assert set(mapping).isdisjoint(inverse) and len(inverse) == len(mapping)
    changed = set()
    for scenario in (0, 1):
        clean, faulty = h.sources(family, scenario)
        assert len(clean) == len(faulty) == 3 and clean[0] == faulty[0]
        for text in clean + faulty:
            assert h.rename(h.rename(text, mapping), inverse) == text
            assert set(h.TOKEN.findall(text)) - h.KEYWORDS <= mapping.keys()
        edits = {(file, loc) for file, (a, b) in enumerate(zip(clean, faulty, strict=True))
                 for loc, (x, y) in enumerate(zip(a.splitlines(), b.splitlines(), strict=True))
                 if x != y}
        assert len(edits) == len({file for file, _ in edits}) == scenario + 1
        assert changed.isdisjoint(edits)
        changed.update(edits)


@pytest.mark.parametrize('family', h.DESIGNS)
def test_different_suites_same_semantics(family):
    streams = [h.stimuli(family, side) for side in h.SIZES]
    assert len(set(map(tuple, (rows[:128] for rows in streams)))) == 3
    for rows, size in zip(streams, h.SIZES.values(), strict=True):
        assert len(rows) == size
        values = h.oracle(family, rows)
        assert len(values) == size and all(0 <= value < 65536 for value in values)
        assert len(set(values)) > 1


def test_locked_packets(tmp_path):
    path = tmp_path / 'held'
    h.lock(path)
    assert h.digest(path / 'lock.json') == PIN
    with pytest.raises(FileExistsError):
        h.lock(path)
    rows = h.read(path / 'lock.json')['rows']
    assert len({row['pair'] for row in rows}) == 12
    assert len({row['id'] for row in rows}) == 24
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        assert a['pair'] == b['pair']
        assert a['variant'] == 'named' and b['variant'] == 'anonymous'
        assert (path / a['id'] / 'spec.md').read_bytes() == (path / b['id'] / 'spec.md').read_bytes()
        for row in (a, b):
            home = path / row['id']
            public = home / 'public'
            case = h.read(public / 'case.json')
            bind(public, case)
            assert set(h.packet(public)) == {'bench.sv', 'case.json', *case['files']}
            assert set(case) == {'files', 'observe', 'expected', 'top'}
            assert len(case['files']) == 3
            for file, digest in row['hashes'].items():
                assert h.digest(home / file) == digest
        for side in h.SIZES:
            def load(r):
                return h.read(path / r['id'] / side / 'case.json')['expected']
            assert load(a) == load(b)


def test_locked_inputs_rejected_before_simulation(tmp_path, monkeypatch):
    path = tmp_path / 'held'
    h.lock(path)
    monkeypatch.setattr(h, 'inspect', lambda *_: pytest.fail('simulation should not start'))
    with pytest.raises(ValueError, match='wrong manifest'):
        h.precheck(path, '0' * 64, 1)
    ids = h.read(path / 'ids.json')
    (path / 'ids.json').write_bytes(h.encoded(ids[:-1]))
    with pytest.raises(ValueError, match='ID set changed'):
        h.precheck(path, PIN, 1)


def test_masking_does_not_waive_controls():
    checks = {side: {name: dict(digest=name, width=16, observations=n, errors=int(name != 'clean'))
                     for name in ('clean', 'fault', 'only_a', 'only_b')}
              for side, n in h.SIZES.items()}
    assert h.validate(checks) == []
    checks['private']['fault']['digest'] = 'only_a'
    assert h.validate(checks) == ['private']
    for label in checks['public']:
        altered = deepcopy(checks)
        altered['public'][label]['errors'] = int(label == 'clean')
        with pytest.raises(ValueError, match='ineffective control stimulus'):
            h.validate(altered)
