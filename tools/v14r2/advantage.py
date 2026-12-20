"""Synthetic counterexamples only. No provider, launcher or external receipt interface."""
from fractions import Fraction
from hashlib import sha256
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLAN = json.loads((ROOT/'configs/v1.4/r2/advantage.json').read_text())
_OLD = (ROOT/'configs/v1.3/advantage.json').read_bytes()
if sha256(_OLD).hexdigest() != PLAN['historical_plan_sha256']:
    raise ValueError('historical protocol drift')
OLD = json.loads(_OLD)
PAIR = OLD['pair_minimum_reduction_percent']
STAGE = OLD['stage_minimum_reduction_percent']
ORDERS = PLAN['order_by_synthetic_project']
FIELDS = PLAN['fields']
METRICS = (*FIELDS, 'uncached_input_tokens', 'total_tokens')
ZERO = (0,) * len(FIELDS)


def _panel():
    """One arithmetic fixture per synthetic project. Columns follow PLAN.fields."""
    raw = {
        'A': (ZERO, (10000, 5000, 1000, 20, 2, 100), ZERO),
        'T': ((200, 0, 0, 1, 0, 5), (6800, 3500, 800, 15, 2, 80), ZERO),
        'D': ((500, 0, 0, 1, 0, 5), (4500, 2500, 700, 11, 2, 65), ZERO),
    }
    return [[dict(fixture=True, arm=a, project=i, phases=list(raw[a]), verified=True)
             for a in order] for i, order in enumerate(ORDERS)]


def _cost(phases):
    if len(phases) != len(PLAN['phases']):
        raise ValueError('missing cost phase')
    amounts = dict.fromkeys(FIELDS, 0)
    for block in phases:
        for name, value in zip(FIELDS, block, strict=True):
            if type(value) is not int and not (
                    name == 'end_to_end_wall_seconds' and type(value) is float and math.isfinite(value)):
                raise ValueError('invalid accounting data')
            if value < 0:
                raise ValueError('negative cost')
            amounts[name] += Fraction(str(value))
        if block[1] > block[0]:
            raise ValueError('cached input exceeds input')
    amounts['uncached_input_tokens'] = amounts['input_tokens'] - amounts['cached_input_tokens']
    amounts['total_tokens'] = amounts['input_tokens'] + amounts['output_tokens']
    return amounts


def _meets(left, right, targets):
    return all(left[k] > 0 and right[k]*100 <= left[k]*(100-pct) for k, pct in targets.items())


def _delta(left, right):
    return {k: float(1-right[k]/left[k]) if left[k] else None for k in STAGE}


def _stress(panel):
    """Fail closed on omissions. Costs in incomplete cells are lower bounds."""
    if len(panel) != len(ORDERS):
        raise ValueError('one slot required per scheduled synthetic project')
    totals = {a: dict.fromkeys(METRICS, 0) for a in PLAN['arms']}
    repairs = dict.fromkeys(totals, 0)
    missing, over, unverified = [], [], []
    pair_miss, project_miss, policy_miss = [], [], []
    ad_by_project = []
    for i, (order, rows) in enumerate(zip(ORDERS, panel, strict=True)):
        cost, eligible = {}, set()
        for arm, r in zip(order, rows, strict=True):
            if r is None:
                missing.append([i, arm])
                continue
            if (r.get('fixture') is not True or r.get('arm') != arm or r.get('project') != i
                    or type(r.get('verified')) is not bool):
                raise ValueError('invalid synthetic order, scope or verification')
            cost[arm] = _cost(r['phases'])
            for k in METRICS:
                totals[arm][k] += cost[arm][k]
            if any(cost[arm][k] > limit for k, limit in OLD['per_arm_limits'].items()):
                over.append([i, arm])
            elif r['verified']:
                eligible.add(arm)
                repairs[arm] += 1
            if not r['verified']:
                unverified.append([i, arm])
        ad_by_project.append(_delta(cost['A'], cost['D']) if {'A','D'} <= cost.keys() else None)
        if not {'A','D'} <= eligible or not _meets(cost['A'], cost['D'], PAIR):
            pair_miss.append(i)
        if not {'A','D'} <= eligible or not _meets(cost['A'], cost['D'], STAGE):
            project_miss.append(i)
        # A policy gain must exceed manual selection on some axis without other regressions.
        if (not {'T','D'} <= eligible or any(cost['D'][k] > cost['T'][k] for k in STAGE)
                or not any(cost['D'][k] < cost['T'][k] for k in STAGE)):
            policy_miss.append(i)
    complete = not missing
    overall = complete and _meets(totals['A'], totals['D'], STAGE)
    return dict(synthetic_projects=len(ORDERS), measured_arms=3*len(ORDERS)-len(missing),
                missing=missing, over_budget=over, unverified=unverified, repairs=repairs,
                pair_misses=pair_miss, project_misses=project_miss, policy_misses=policy_miss,
                aggregate_cost_only=overall, ad_reductions_by_project=ad_by_project,
                stricter_fixture_screen=bool(overall and not (over or unverified or pair_miss
                                                              or project_miss or policy_miss)),
                reductions={a+b: _delta(totals[a], totals[b]) if complete else None
                            for a,b in ('AD','AT','TD')},
                observed_cost={a:{k:float(v) for k,v in d.items()} for a,d in totals.items()},
                per_repair={a:({k:float(v/repairs[a]) for k,v in d.items()} if complete and repairs[a]
                               else None) for a,d in totals.items()})


def report():
    """Generate disjoint counterexamples. No observations come from a tested Agent."""
    cases = {}
    for case in ('positive_control','fallback_cost','weak_project','lost_repair',
                 'tools_only','extra_simulation','missing_measurement','simple_requests'):
        panel = _panel()
        last = {row['arm']:row for row in panel[-1]}
        if case == 'fallback_cost':
            last['D']['phases'][1:] = [ZERO,last['A']['phases'][1]]
        elif case == 'weak_project':
            last['D']['phases'][1] = (7000,3900,700,17,2,90)
        elif case == 'lost_repair':
            last['D']['verified'] = False
        elif case == 'tools_only':
            for group in panel:
                by_arm = {row['arm']:row for row in group}
                by_arm['T']['phases'] = by_arm['D']['phases'].copy()
        elif case == 'extra_simulation':
            last['D']['phases'][0] = (500,0,0,1,1,5)
        elif case == 'missing_measurement':
            panel[-1][ORDERS[-1].index('T')] = None
        elif case == 'simple_requests':
            for group in panel:
                for row in group:
                    row['phases'][1] = (100,0,20,1,1,2)
        cases[case] = _stress(panel)
    return dict(schema=PLAN['schema'], status='NOT_RUN', sessions_authorized=0, actual_sessions=0,
                approved_tokens=0, launch_available=False, advantage_demonstrated=False,
                universal_advantage='UNPROVEN', actual_cost_currency='UNKNOWN',
                historical_plan_sha256=PLAN['historical_plan_sha256'],
                pair_minimum_percent=PAIR, stage_minimum_percent=STAGE,
                budget=OLD['per_arm_limits'], scope=PLAN['scope'], fixtures=cases)


if __name__ == '__main__':
    print(json.dumps(report(), sort_keys=True, indent=2, allow_nan=False))
