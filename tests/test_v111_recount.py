from copy import deepcopy

import pytest

from tools.v111.recount import DOC, read, recount, validate_pair, validate_row


def test_published_arms_and_rejections():
    report, table = recount()
    assert report == (DOC/'summary.json').read_text()
    assert table == (DOC/'cases.csv').read_text()


def test_partial_tie_proof_is_not_a_certificate():
    trials = {h:dict(lines=1, status='PASS') for h in 'abc'}
    base = dict(attempts=list(trials), kinds=dict.fromkeys(trials, 'guard'), proxy_pairs=0,
                passing=3, status='AMBIGUOUS', selected=None)
    certified = dict(passing=3, status='EQUIVALENT', selected='a', proof=dict(
        status='PROVED', candidates=3, members=list(trials), sites=1,
        proofs=[dict(equivalent=True, evaluations=16, method='COMPLETE_FOUR_STATE_DOMAIN')]))
    assert validate_pair(base, certified, trials, 24) == list(trials)
    for key, value in [('members',['a','b']), ('status','UNKNOWN'), ('proofs',[])]:
        damaged = deepcopy(certified)
        damaged['proof'][key] = value
        with pytest.raises(ValueError):
            validate_pair(base, damaged, trials, 24)


def test_cached_attempt_removal_and_budget_drift():
    rows = read(DOC/'control-ledger.json')['rows']
    uid = next(k for k,v in rows.items() if v.get('trials'))
    ticket = read(DOC/'control-preflight.json')['checks'][uid]
    for mutate in ('proxy','unseen','cost'):
        row = deepcopy(rows[uid])
        if mutate == 'proxy':
            row['arms']['A24']['proxy_pairs'] = 65
        elif mutate == 'unseen':
            row['trials']['0'*64] = next(iter(row['trials'].values()))
        else:
            row['simulations'] += 1
        with pytest.raises(ValueError):
            validate_row(row, ticket)


def test_blocked_projects_count_as_zero():
    with pytest.raises(ValueError):
        validate_row(dict(error='SKIPPED'), dict(profile='blocked'))
