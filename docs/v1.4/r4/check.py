"""Check the redacted snapshot and recompute descriptive leave-one-project-out results."""
import csv
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SEAL = 'faae97f5b71ea7aecab5eab5d84e343991ad8112bdc509d8796356d4c91d6434'


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(name):
    path = ROOT / name
    require(path.parent == ROOT and path.is_file() and not path.is_symlink(), 'invalid file')
    return path.read_bytes()


def load(name):
    return json.loads(read(name))


def digest(name):
    return sha256(read(name)).hexdigest()


def check():
    require(digest('seal.json') == SEAL, 'registration changed')
    for path, expected in load('seal.json').items():
        require(digest(path) == expected, 'plan changed')
    s, cross, plan = (load(k + '.json') for k in ('summary', 'independent', 'plan'))
    require(digest('common-task.txt') == plan['common_prompt_sha'], 'instructions')
    require(digest('closed.json') == s['closed_sha256'], 'completion')
    require(SEAL == s['registration'] == cross['seal'], 'registration')
    require(cross['distinct_sessions'] == cross['attempts'] == s['sessions'] == 8, 'session count')
    order = plan['order']
    require(order == {'1': 'AD', '3': 'DA', '5': 'DA', '6': 'AD'}, 'schedule')
    require(order.keys() == load('closed.json').keys() == s['pairs'].keys() == cross['pairs'].keys(), 'cohort')
    metrics = ['input', 'uncached', 'total', 'output', 'tools', 'seconds']
    rows = list(csv.DictReader(read('sessions.csv').decode().splitlines()))
    require([(v['project'], v['arm']) for v in rows] ==
            [(i, arm) for i in order for arm in order[i]], 'session order')
    for v in rows:
        i, arm = v['project'], v['arm']
        x = s['pairs'][i][arm]
        y = cross['pairs'][i][arm]
        require(all(str(x[k]) == v[k] for k in v.keys() - {'project', 'arm'}), 'CSV')
        require(all(x[k] == y['elapsed' if k == 'seconds' else k] for k in metrics), 'independent totals')
        require(x['input'] == x['cached'] + x['uncached'] and x['total'] == x['input'] + x['output'], 'usage')
        require(x['simulations'] == 2 and x['tools'] == len(x['command_status']), 'tools')
        require(x['passed'] == y['tests_pass'] and y['eligible'] and x['matches_reference'] == y['exact'], 'repair')
        require(x['public_failures'] == x['extra_failures'] == 0 and x['initial_errors'] > 0, 'tests')
        require(x['initial_errors'] == load('preflight-' + i + '.json')['mismatches'], 'original')
    pairs = s['pairs']
    count = 0
    for i, v in pairs.items():
        a, d = v['A'], v['D']
        ok = (5*d['input'] <= 4*a['input'] and 4*d['uncached'] <= 3*a['uncached']
              and d['tools'] <= a['tools'] and d['seconds'] <= a['seconds'] and d['passed'])
        require(ok == v['qualified'] == cross['pairs'][i]['pair_numeric'], 'pair gate')
        count += ok
    require(count == cross['pair_numeric_count'] == s['pair_numeric'], 'pair count')
    result = {}
    for omitted in [None, *order]:
        a, d = [{k: sum(v[arm][k] for i, v in pairs.items() if i != omitted)
                 for k in metrics + ['passed']} for arm in 'AD']
        reductions = {k: round(100*(a[k]-d[k])/a[k], 4) for k in metrics}
        if omitted is None:
            for arm, totals in [('A', a), ('D', d)]:
                require(all(s[arm][k] == v for k, v in totals.items()), 'inconsistent aggregate')
            require(all(s['savings_pct'][k] == v for k, v in reductions.items()), 'savings')
            gate = all(d[k]*100 <= a[k]*(100-t) for k, t in
                       [('input', 40), ('uncached', 25), ('tools', 30), ('seconds', 20)])
            gate = gate and d['passed'] >= max(a['passed'], 1)
            require(gate == s['stage_numeric'] == cross['stage_numeric'], 'cohort gate')
        result['without_' + omitted if omitted else 'all'] = reductions
    return {'cohort_numeric': gate, 'pairs_qualified': count, 'savings_pct': result,
            'scope': 'Redacted consistency only. Raw CLI records are not included.'}


if __name__ == '__main__':
    print(json.dumps(check(), indent=2, sort_keys=True))
