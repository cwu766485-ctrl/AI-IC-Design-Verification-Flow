"""Check the independent synthetic challenge contract, without exposing it to inference."""
import json

from tools.v15.challenge import CYCLES, SEED, generate


def test_paired_challenge_has_no_answer_fields_and_exactly_one_changed_line(tmp_path):
    root = tmp_path/'sample'
    rows = generate(root)
    assert json.loads((root/'truth.json').read_text()) == rows
    assert len({row['id'] for row in rows}) == len(rows) == 48
    assert len({row['family'] for row in rows}) == 8
    assert len({row['fault'] for row in rows}) == 24
    for row in rows:
        case = root/row['id']
        inputs, clean = case/'buggy', case/'fixed'
        manifest = json.loads((inputs/'case.json').read_text())
        assert set(manifest) == {'files', 'top', 'observe', 'expected'}
        assert len(manifest['files']) == 6
        assert len(manifest['expected']) == CYCLES
        assert {f.name for f in inputs.iterdir()} == {*manifest['files'], 'case.json', 'bench.sv'}
        differences = [(f.name, n) for f in inputs.iterdir()
                       for n, (a, b) in enumerate(zip(f.read_text().splitlines(),
                         (clean/f.name).read_text().splitlines(), strict=True), 1) if a != b]
        assert differences == [(row['file'], row['line'])]
    for named, anon in zip(rows[::2], rows[1::2], strict=True):
        assert named['fault'] == anon['fault'] and not named['anonymous'] and anon['anonymous']
        assert (named['file'], named['line']) == (anon['file'], anon['line'])
        a, b = [root/r['id']/'buggy' for r in (named, anon)]
        ma, mb = [json.loads((p/'case.json').read_text()) for p in (a, b)]
        assert ma['expected'] == mb['expected']
        assert ma['observe'] != mb['observe'] and ma['top'] != mb['top']
        for name in ma['files']:
            assert (a/name).read_bytes() != (b/name).read_bytes()
            assert (a/name).stat().st_size == (b/name).stat().st_size


def test_seed_changes_stimulus_only(tmp_path):
    a, b = tmp_path/'one', tmp_path/'two'
    rows = generate(a, SEED)
    assert rows == generate(b, 0x15B88)
    for row in rows:
        source, extra = [base/row['id']/'buggy' for base in (a, b)]
        for path in source.iterdir():
            if path.name in {'bench.sv', 'case.json'}:
                assert path.read_bytes() != (extra/path.name).read_bytes()
            else:
                assert path.read_bytes() == (extra/path.name).read_bytes()
