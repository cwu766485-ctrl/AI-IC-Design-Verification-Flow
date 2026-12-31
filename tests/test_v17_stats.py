"""Purely artificial score records. No RTL, solver, or actual evaluation output."""
from copy import deepcopy
from hashlib import sha256

import pytest

from tools.v17 import stats


def fake(passed, cap, paired):
    rec = dict(attempts=cap, attempts_paired=cap//2 if paired else 0, status='UNKNOWN',
               passed=False, selected=None, public_passes=0)
    if passed:
        rec.update(passed=True, status='UNIQUE', selected=sha256(str(paired).encode()).hexdigest(),
                   public_passes=1, files=1+int(paired), sites=1+int(paired),
                   extra={k:dict(passed=True, checked=10, original_failed=8,
                                 mismatches=0, width=3) for k in ('private','stress')})
    return rec


def fixture(families=8, scenarios=2):
    rows, manifest = {}, []
    for i in range(families):
        for j in range(scenarios):
            for variant in ['named','anonymous']:
                pair = f'{i}-{j}'
                uid = pair+'-'+variant
                manifest.append(dict(id=uid, pair=pair, family=str(i), variant=variant))
                arms = {k:fake(k.startswith('joint'), cap, k.startswith(('joint','static')))
                        for k,cap in stats.KEYS.items()}
                rows[uid] = dict(arms=arms, public_runs=42, unique_selected=1)
    return dict(rows=rows, pin='f'*64, fixtures=['private','stress']), manifest


def test_cluster_exact_sign_not_individual_edits():
    report, manifest = fixture()
    result = stats.summarize(report,manifest)
    assert result['n']==16 and result['families']==8 and result['representations']==32
    single = result['primary']['joint_vs']['single']
    assert (single['wins'],single['ties'],single['losses'])==(16,0,0)
    assert single['family_sign']==dict(wins=8,losses=0,ties=0,exact_two_sided_p=2/256)
    assert single['min_leave_one_family_out_pp']==100
    assert result['primary']['arms']['joint']['raw']['attempts']==24*32
    assert result['diagnostic_72']['arms']['joint']['raw']['attempts']==72*32
    assert 'legacy' not in result['diagnostic_72']['arms']
    assert result['shared_cost']['public_runs_including_original']==42*32
    assert result['shared_cost']['evaluator_runs']==128


def test_rename_disagreement_and_worker_error_never_removed():
    report, groups = fixture(2,1)
    report['rows']['0-0-anonymous']['arms']['joint_24'] = fake(False,24,True)
    report['rows']['1-0-named'] = dict(error='ValueError')
    result = stats.summarize(report,groups)
    arm = result['primary']['arms']['joint']
    assert arm['n']==2 and arm['passed']==0
    assert arm['naming']==dict(named=1,anonymous=1,discordant=2)
    assert result['primary']['joint_vs']['legacy']['family_sign']['exact_two_sided_p']==1
    assert result['diagnostic_72']['arms']['joint']['passed']==1
    assert result['shared_cost']['complete'] is False
    assert result['worker_errors']=={'1-0-named':'ValueError'}


def test_cluster_leaveout_and_losses():
    report, _ = fixture(1,2)
    groups = {uid:('A' if 'named' in uid else 'B') for uid in report['rows']}
    for uid,row in report['rows'].items():
        if groups[uid]=='B':
            row['arms']['legacy_24']=fake(True,24,False)
            row['arms']['joint_24']=fake(False,24,True)
            row['unique_selected']=2
    stats_out = stats.summarize(report,groups)
    assert not stats_out['paired']
    assert 'naming' not in stats_out['primary']['arms']['joint']
    contrast=stats_out['primary']['joint_vs']['legacy']
    assert (contrast['wins'],contrast['ties'],contrast['losses'])==(2,0,2)
    assert contrast['family_sign']['exact_two_sided_p']==1
    assert contrast['leave_one_family_out_pp']=={'A':-100,'B':100}
    assert contrast['min_leave_one_family_out_pp']==-100


def test_one_project_loo_undefined_and_multiple_public_passes():
    report, _ = fixture(1,1)
    groups={uid:'only' for uid in report['rows']}
    for row in report['rows'].values():
        row['arms']['joint_24']['public_passes']=3
        row['arms']['static_24'].update(status='AMBIGUOUS',public_passes=2)
    result=stats.summarize(report,groups)
    assert result['primary']['joint_vs']['legacy']['min_leave_one_family_out_pp'] is None
    assert result['primary']['arms']['static']['passed']==0
    assert result['primary']['arms']['joint']['passed']==2


def test_counterexample_is_not_success():
    report, groups = fixture(1,1)
    row=next(iter(report['rows'].values()))
    for cap in (24,72):
        rec=row['arms'][f'joint_{cap}']
        rec['extra']['stress'].update(mismatches=3,passed=False)
        rec['passed']=False
    result=stats.summarize(report,groups)
    joint=result['primary']['arms']['joint']
    assert joint['passed']==0 and joint['raw']['rejected_on_extra']==1


@pytest.mark.parametrize('record', [
    {'attempts':25}, {'attempts_paired':35}, {'passed':False}, {'public_passes':0},
    {'status':'AMBIGUOUS'}, {'selected':None}, {'extra':{}}, {'sites':0}, {'files':3}
])
def test_untrusted_record_rejected(record):
    scores,groups=fixture(1,1)
    next(iter(scores['rows'].values()))['arms']['joint_24'].update(record)
    with pytest.raises(ValueError):
        stats.summarize(scores,groups)


def test_missing_and_duplicate_pairs_rejected():
    scores,groups=fixture(1,1)
    for broken in (groups[:1], groups*2, [groups[0],dict(groups[1],family='B')]):
        with pytest.raises(ValueError):
            stats.summarize(scores,broken)
    before=deepcopy(scores)
    scores['rows'].pop(groups[0]['id'])
    with pytest.raises(ValueError):
        stats.summarize(scores,groups)
    next(iter(before['rows'].values()))['arms'].pop('static_72')
    with pytest.raises(ValueError):
        stats.summarize(before,groups)
