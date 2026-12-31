"""The diagnostic is a read-only comparison, even when edits are ambiguous."""
import pytest

from tools.v19.reach import changes, measure


def sample(file, line, *, bits=3, tree='other'):
    return dict(edits=[dict(file=file, line=line)], tree=tree, wrong_bits=bits,
                status='FAIL' if bits else 'PASS')


def test_file_identity_and_joint_coverage():
    sites, meta = changes({'a':'x', 'b':'x'}, {'a':'y', 'b':'z'})
    assert sites == {('a',1), ('b',1)}
    assert meta['unequal_hunks'] == 0
    a, b = sample('a',1), sample('b',1)
    result = measure(sites, False, [a,b], 'fixed')
    assert result['touched_union'] == 2 and result['most_touched_together'] == 1
    assert result['all_locations_one_attempt'] is False
    joint = dict(a, edits=a['edits']+b['edits'])
    assert measure(sites, False, [joint], 'fixed')['all_locations_one_attempt'] is True


@pytest.mark.parametrize('original,fixed,lines,extra,deleted', [
    ('a\nb', 'a\nc\nb', set(), 1, 0),
    ('a\nc\nb', 'a\nb', {2}, 0, 1),
    ('a\nc\nb', 'a\nd\ne\nb', {2}, 1, 0),
    ('a\nc\nb', 'c\na\nb', {2}, 1, 1),
])
def test_asymmetric_hunk_abstains(original, fixed, lines, extra, deleted):
    sites, meta = changes({'a':original}, {'a':fixed})
    assert sites == {('a',i) for i in lines}
    assert meta['surplus_new'] == extra and meta['surplus_old'] == deleted
    assert measure(sites, meta['unequal_hunks'], [sample('a',2)], 'fixed')[
        'all_locations_one_attempt'] is None


def test_no_residual_for_rejected_trial_and_pass_does_not_mean_identical():
    rejected = dict(edits=[dict(file='a',line=1)], status='REJECTED')
    sites = {('a',1)}
    assert measure(sites, False, [rejected], 'fixed')['min_public_wrong_bits'] is None
    result = measure(sites, False, [rejected, sample('a',1,bits=0)], 'fixed')
    assert result['min_public_wrong_bits'] == 0 and result['byte_identical_trees'] == 0
    assert result['measured'] == 1 and result['attempts'] == 2
    assert measure(sites, False, [sample('a',1,bits=0,tree='fixed')], 'fixed')[
        'byte_identical_trees'] == 1


def test_inconsistent_measurements_cannot_improve_diagnostic():
    with pytest.raises(ValueError, match='residual'):
        measure(set(), False, [dict(sample('a',1),wrong_bits=0)], 'fixed')
    with pytest.raises(ValueError, match='manifest'):
        changes({'a':'x'}, {'b':'x'})
