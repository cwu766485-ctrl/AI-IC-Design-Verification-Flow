"""The scorer can be tested without an account, raw transcripts or simulators."""

import pytest

from tools.v161 import score as s


def sample():
    rows, fixtures = [], {}
    for i, order in s.ORDER.items():
        fixtures[i] = dict(checks={
            'public_fixed': dict(checked=8, width=5),
            'private_fixed': dict(checked=10, width=9),
        }, contexts={k: dict(size=j, brief_sha=k * 64) for k, j in [('B', 9), ('G', 12)]})
        for arm in order:
            n = 16 if arm == 'A' else 8
            rows.append(dict(case=i, repository=s.repository(i), arm=arm, order=order,
                             eligible=True, bound=True, passed=True, input=n, cached=4,
                             uncached=n-4, output=2, total=n+2, tools=2, seconds=7,
                             preparation=1, prompt_bytes=dict(A=50, B=60, G=63)[arm],
                             simulations=2, edits=1, bad_quotes=0, isolated=True,
                             public=dict(checked=8, width=5, failures=0, passed=True),
                             extra=dict(checked=10, width=9, failures=0, passed=True)))
    return rows, fixtures


def test_triads_preserve_separate_widths_and_include_all_costs():
    rows, controls = sample()
    results = s.summarize(rows, controls)
    assert results['totals']['G']['passed'] == 3
    assert results['effects']['A-to-G']['estimate']['total_pct'] == pytest.approx(44.44444)
    assert len(s.table(rows).splitlines()) == 10
    rows[2].update(bound=False, passed=False, simulations=1)
    for k in s.SIDES:
        rows[2][k] = dict(checked=0, failures=None, width=None, passed=False)
    changed = s.summarize(rows, controls)
    assert changed['totals']['G']['passed'] == 2
    assert changed['effects']['B-to-G']['lost'] == 1
    assert changed['totals']['G']['total'] == results['totals']['G']['total']


@pytest.mark.parametrize('change', [
    dict(arm='G'), dict(repository='other/repo'), dict(isolated=False),
    dict(eligible=False), dict(bad_quotes=2), dict(prompt_bytes=40),
    dict(total=9), dict(tools=51), dict(simulations=3), dict(seconds=600.001),
    dict(preparation=-1), dict(edits='1'), dict(uncached=4), dict(passed=False),
    dict(session_id='must-not-export'), dict(answer='must-not-export'),
    dict(extra=dict(checked=10, width=5, failures=0, passed=True)),
    dict(public=dict(checked=7, width=5, failures=0, passed=True)),
    dict(public=dict(checked=8, width=5, failures=0, passed=True, raw='private')),
])
def test_reject_unqualified_or_nonpublic_row(change):
    rows, controls = sample()
    rows[0].update(change)
    with pytest.raises(ValueError):
        s.summarize(rows, controls)


def test_missing_duplicate_or_reordered_rows():
    rows, controls = sample()
    for invalid in (rows[:-1], rows + rows, rows[::-1]):
        with pytest.raises(ValueError):
            s.summarize(invalid, controls)


def test_wrong_seal_is_rejected(tmp_path):
    (tmp_path / 'seal.json').write_text('{}')
    with pytest.raises(ValueError, match='artifact digest'):
        s.controls(tmp_path)
