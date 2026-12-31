"""The released recount must reject changed selections, budgets and outcome drift."""
import csv
import io
import pytest

from tools.v19.recount import DOC, read, recount, validate_arm, validate_row


def test_recount():
    result, table = recount()
    assert result == read(DOC/'offline/summary.json')
    assert table == (DOC/'offline/cases.csv').read_text()
    assert len(list(csv.DictReader(io.StringIO(table)))) == 34 * 3
    assert result['primary'] == dict(positive_transfer=False, broad_improvement=False)
    score = result['fresh']['comparisons']['blocks_vs_v18']
    assert (score['wins'], score['losses'], score['ties']) == (1, 0, 6)
    assert score['min_leave_one_family_out_pp'] == 0
    assert score['family_sign']['exact_two_sided_p'] == 1


def winner():
    return next(row for row in read(DOC/'offline/b.json')['rows'].values() if row['arms']['blocks']['passed'])


@pytest.mark.parametrize('change', [
    lambda row: row.update(public_runs=row['public_runs']+1),
    lambda row: row['arms'].pop('symbolic'),
    lambda row: row['proxy'].update(single=193),
    lambda row: row['generation'].update(bounds=161),
    lambda row: row['arms']['blocks'].update(attempts=25),
    lambda row: row['arms']['blocks'].update(selected='f'*64),
    lambda row: row['arms']['blocks'].update(proxy_pairs=65),
    lambda row: row['arms']['blocks'].update(identical_to_upstream=True),
    lambda row: row['arms']['blocks']['trials'][0].update(lines=9),
    lambda row: row['arms']['blocks']['trials'][0].update(errors=-1),
    lambda row: row['arms']['blocks']['extra'].pop('stress'),
    lambda row: row['arms']['blocks']['extra']['stress'].update(mismatches=1),
    lambda row: row['arms']['blocks']['extra']['private'].update(original_failed=0),
    lambda row: row['arms']['blocks']['extra']['private'].update(checked=0),
    lambda row: row['arms']['symbolic']['extra']['stress'].update(outcomes='a'*64),
    lambda row: row['arms']['v18'].update(passed=True),
])
def test_bad_ledger(change):
    row = winner()
    change(row)
    with pytest.raises(ValueError):
        validate_row(row)


def test_public_tie_cannot_be_credited():
    row = winner()
    arm = row['arms']['blocks']
    best = next(t for t in arm['trials'] if t['status']=='PASS')
    other = next(t for t in arm['trials'] if t['status']=='FAIL')
    other.update(status='PASS', errors=0, lines=best['lines'],files=1)
    arm['public_passes'] += 1
    with pytest.raises(ValueError, match='public verdict'):
        validate_arm(arm, {}, {}, row['reference_tree'])
    arm.update(status='AMBIGUOUS', selected=None, passed=False)
    del arm['extra']
    validate_arm(arm, {}, {}, row['reference_tree'])
