from copy import deepcopy

import pytest

from tools.v161.audit import DOC, read, summarize


@pytest.mark.parametrize('cohort',('external','stress','history'))
def test_aggregate_and_refuse_missing_data(cohort):
    report=read(DOC/(cohort+'.json'))
    audit=read(DOC/(cohort+'-audit.json'))
    assert report['seal']==audit['seal']
    assert audit['counts']==summarize(report,audit['details'])
    changed=deepcopy(report)
    changed['rows'].pop(next(iter(changed['rows'])))
    with pytest.raises(ValueError,match='missing audit'):
        summarize(changed,audit['details'])


def test_renames_are_paired_not_extra_trials():
    report=read(DOC/'stress.json')
    assert {v['n'] for v in report['summary'].values()}=={24}
    assert len(report['rows'])==48
    next(iter(report['rows'].values()))['family']='changed'
    with pytest.raises(ValueError,match='pairing'):
        summarize(report,read(DOC/'stress-audit.json')['details'])


@pytest.mark.parametrize('cohort', ('external', 'history'))
def test_exact_reach_counts_all_frozen_candidates(cohort):
    audited = read(DOC / (cohort + '-audit.json'))
    result = read(DOC / (cohort + '-reach.json'))
    assert result['seal'] == audited['seal']
    assert result['rows'].keys() == audited['details'].keys()
    assert result['pools'] == sum(r['pool'] for r in audited['details'].values())
    assert result['exact'] == sum(r['exact_tree_found'] for r in result['rows'].values())
    for key, row in result['rows'].items():
        assert row['count'] == audited['details'][key]['pool']
        assert row['exact_tree_found'] or not any(row['exact_tree_tried'].values())


def test_example_matches_both_independent_widths():
    orig = read(DOC / 'precheck.json')['1']['checks']
    report = read(DOC / 'check-example.json')
    assert report['status'] == 'VERIFIED'
    assert orig['public_fixed']['width'] != orig['private_fixed']['width']
    for fixture, reference in [('public', 'public_fixed'), ('extra', 'private_fixed')]:
        assert report['candidate'] == orig[reference]['tree']
        for field in ('outcomes', 'checked', 'width', 'failures'):
            assert report['fixtures'][fixture][field] == orig[reference][field]


def test_missing_compat_archive_is_not_success(tmp_path):
    from tools.v161.compat import audit

    result = audit(tmp_path / 'missing-first', tmp_path / 'missing-second')
    assert result['blocked'] == result['submissions'] == 24
    assert result['passed'] == result['regressions'] == 0
