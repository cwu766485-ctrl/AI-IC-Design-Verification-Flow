"""No model or dataset needed. All observations below are arithmetic fixtures."""
from itertools import permutations
import json

import pytest

from tools.v14r2.advantage import OLD, ORDERS, PAIR, STAGE, ZERO, _cost, _meets, _panel, _stress, report


def test_synthetic_only_balanced_schedule_and_refusal():
    result = report()
    assert set(ORDERS) == {''.join(p) for p in permutations('ATD')} and len(ORDERS) == 6
    assert result['status'] == 'NOT_RUN' and result['advantage_demonstrated'] is False
    assert result['sessions_authorized'] == result['actual_sessions'] == result['approved_tokens'] == 0
    assert not result['launch_available']
    assert [k for k,v in result['fixtures'].items() if v['stricter_fixture_screen']] == ['positive_control']
    assert json.dumps(result, allow_nan=False) == json.dumps(report(), allow_nan=False)


def test_total_budget_win_can_hide_a_losing_project():
    sample = report()['fixtures']['fallback_cost']
    assert sample['aggregate_cost_only'] and sample['pair_misses'] == [5]
    assert sample['observed_cost']['D']['input_tokens'] == 35500
    assert sample['observed_cost']['D']['uncached_input_tokens'] == 18000
    assert sample['observed_cost']['D']['tool_calls'] == 81
    assert sample['observed_cost']['D']['end_to_end_wall_seconds'] == 455
    assert sample['ad_reductions_by_project'][-1]['input_tokens'] == -.05
    assert sample['ad_reductions_by_project'][-1]['uncached_input_tokens'] == -.1


def test_pair_and_stage_percentages_do_not_imply_each_project_met_stage_target():
    fixture = report()['fixtures']['weak_project']
    assert fixture['aggregate_cost_only'] and not fixture['pair_misses']
    assert fixture['project_misses'] == [5]


def test_separates_tools_from_policy():
    fixture = report()['fixtures']['tools_only']
    assert fixture['reductions']['AT'] == fixture['reductions']['AD']
    assert all(r == 0 for r in fixture['reductions']['TD'].values())
    assert len(fixture['policy_misses']) == 6


def test_missing_measurement_not_imputed():
    fixture = report()['fixtures']['missing_measurement']
    assert fixture['measured_arms'] == 17 and fixture['missing'] == [[5, 'T']]
    assert all(v is None for v in fixture['reductions'].values())
    assert all(v is None for v in fixture['per_repair'].values())


def test_overrun_or_failed_repairs_stay_in_cost():
    fixtures = report()['fixtures']
    assert fixtures['extra_simulation']['observed_cost']['D']['simulation_count'] == 13
    for key in ('lost_repair','extra_simulation'):
        assert fixtures[key]['repairs']['D'] == 5
        assert fixtures[key]['per_repair']['D']['input_tokens'] == 6000


def test_no_declared_repairs_means_no_cost_per_repair():
    panel = _panel()
    for row in panel:
        for r in row:
            r['verified'] = False
    result = _stress(panel)
    assert not result['stricter_fixture_screen']
    assert result['per_repair'] == dict(A=None,T=None,D=None)


@pytest.mark.parametrize('index,limit,excess',[(0,499999,1), (3,50,1), (4,2,1), (5,600,.001)])
def test_equal_budget_and_charging_preprocessing(index,limit,excess):
    panel = _panel()
    a = panel[0][0]
    assert a['arm'] == 'A'
    values = [500,0,1,10,1,1]
    values[index] = limit
    a['phases'] = [ZERO,tuple(values),ZERO]
    assert not _stress(panel)['over_budget']
    pre = [0]*6
    pre[index] = excess
    a['phases'][0] = tuple(pre)
    assert _stress(panel)['over_budget'] == [[0,'A']]


@pytest.mark.parametrize('invalid', [
    (50,51,1,1,1,1), (True,0,1,1,1,1), (50,0,1,1,1,-1),
    (50,0,1,1,1,float('nan')), (50,0,1,1,1,float('inf')), (50,0,1,1,1)])
def test_malformed_metering(invalid):
    with pytest.raises(ValueError):
        _cost([ZERO,invalid,ZERO])


@pytest.mark.parametrize('field,value',[('fixture',False),('arm','T'),('project',1),('verified',1)])
def test_cannot_change_scope(field,value):
    rows = _panel()
    rows[0][0][field] = value
    with pytest.raises(ValueError):
        _stress(rows)


def test_incomplete_tasks_or_missing_phases():
    with pytest.raises(ValueError):
        _stress(_panel()[:2])
    with pytest.raises(ValueError):
        _cost([ZERO, ZERO])


@pytest.mark.parametrize('targets',[PAIR,STAGE])
def test_exact_boundary_and_zero_denominators(targets):
    assert OLD['sessions_authorized'] == 0
    base = dict.fromkeys(targets,100)
    costs = {name:100-pct for name,pct in targets.items()}
    assert _meets(base,costs,targets)
    for field in targets:
        assert not _meets(base,costs|{field:costs[field]+1},targets)
        assert not _meets(base|{field:0},costs|{field:0},targets)
