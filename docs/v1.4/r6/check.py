"""Verify the redacted R6 exports and recompute all cohort comparisons, offline."""
from hashlib import sha256
import csv
from math import comb
from pathlib import Path
from statistics import median
import json

BASE = Path(__file__).resolve().parent
PIN = 'c957103e7a7d14442e73ae4e821a0810845b46df5de1aec4b7e87b98293ee419'
METRICS = ['input', 'uncached', 'total', 'output', 'seconds', 'tools']
COLUMNS = METRICS + ['cached', 'passed', 'bound', 'eligible', 'simulations', 'preparation',
                     'nonzero', 'catalog_warnings', 'edited', 'edits_in_brief']


def require(x, why):
    if not x:
        raise ValueError(why)


def data(name):
    p = BASE / name
    require(p.parent == BASE and p.is_file() and not p.is_symlink(), 'unsafe input')
    return p.read_bytes()


def read(name):
    return json.loads(data(name))


def digest(name):
    return sha256(data(name)).hexdigest()


def savings(a, d):
    return round(100 * (a-d)/a, 4) if a else None


def gate(a, d):
    g = {m: a[m] > 0 and d[m]*100 <= a[m]*(100-rate)
         for m, rate in [('input', 40), ('uncached', 25), ('tools', 30), ('seconds', 20)]}
    g['repair'] = d['passed'] >= max(1, a['passed'])
    return g


def aggregate(items):
    if not items:
        return None
    a, d = [{m: sum(p[k][m] for p in items.values()) for m in COLUMNS} for k in 'AD']
    wins = {m: sum(p['D'][m] < p['A'][m] for p in items.values()) for m in METRICS}
    delta = {m: savings(a[m], d[m]) for m in METRICS}
    medians = {}
    for m in METRICS:
        vals = [savings(p['A'][m],p['D'][m]) for p in items.values() if p['A'][m]]
        medians[m] = round(median(vals), 4) if vals else None
    return dict(ids=list(items), A=a, D=d, savings_pct=delta, median_savings_pct=medians,
                lower_D=wins, repair_counts={x: sum(
                    ('Y' if p['A']['passed'] else 'N')+('Y' if p['D']['passed'] else 'N') == x
                    for p in items.values()) for x in ['YY', 'YN', 'NY', 'NN']})


def sign_test(groups):
    # Descriptive exact paired sign tests, no ties, no assumption of general population sampling.
    result = {}
    for m in METRICS:
        signs = [v['A'][m]-v['D'][m] for v in groups]
        w, l = sum(x>0 for x in signs), sum(x<0 for x in signs)
        p = min(1., 2*sum(comb(w+l,j) for j in range(min(w,l)+1))/2**(w+l))
        result[m] = dict(lower_D=w, lower_A=l, ties=len(signs)-w-l, two_sided=p)
    return result


def primary(projects, full, dropped):
    """Two prespecified directional tests, ties count as non-wins."""
    n = len(projects)
    eligible = all(p[a]['eligible'] for p in projects.values() for a in 'AD')
    quality = all(not p['A']['passed'] or p['D']['passed'] for p in projects.values())
    tests = {}
    for metric in ['total', 'seconds']:
        wins = full['lower_D'][metric]
        tail = sum(comb(n, i) for i in range(wins, n+1)) / 2**n
        keep = [g['A'][metric] - g['D'][metric] for g in dropped.values()]
        gates = dict(all_eligible=eligible, non_regression=quality, distinct_owners=len(dropped)==n,
                     total_lower=full['D'][metric] < full['A'][metric],
                     median_lower=full['median_savings_pct'][metric] > 0,
                     leave_one_out=min(keep)>0, directional_sign=tail<=0.025)
        tests[metric] = dict(gates=gates, passed=all(gates.values()), wins=wins, pairs=n,
                             one_sided_p=tail, threshold=0.025)
    return tests


def analyze():
    run, audit, plan = [read(n+'.json') for n in ['sessions','independent','plan']]
    require(run['seal'] == audit['seal'] == PIN == digest('seal.json'), 'registration digest')
    for n, h in read('seal.json').items():
        require(digest(n) == h, 'preflight changed')
    require(digest('closed.json') == run['closed_sha256'], 'completion digest')
    require(plan['common_prompt_sha'] == digest('common-task.txt'), 'task digest')
    require(audit['status'] == 'AUDITED' and run['sessions'] == audit['distinct_sessions']
            == audit['attempts'] == plan['maximum'] == 12, 'cohort incomplete')
    projects = run['projects']
    require(projects.keys() == plan['order'].keys() == read('closed.json').keys()
            == audit['pairs'].keys() and len(projects) == 6, 'cohort mismatch')
    require(plan['projects']==digest('projects.json') and plan['github_blobs']==digest('github-blobs.json'),
            'upstream drift')
    mapping = read('projects.json')
    require((BASE/'sessions.csv').is_file(), 'missing sessions CSV')
    csv_data = csv.DictReader(data('sessions.csv').decode().splitlines())
    wanted = ['repository','arm','order','public_failures','extra_failures','passed','bound','eligible',
              'input','cached','uncached','output','total','tools','seconds','preparation','simulations',
              'nonzero','catalog_warnings','edited','edits_in_brief','reference_match']
    require(csv_data.fieldnames == wanted, 'CSV columns')
    rows = list(csv_data)
    require(len(rows) == 12, 'session CSV size')
    expected = [(i, k) for i,p in projects.items() for k in p['order']]
    for (i,k), row in zip(expected, rows, strict=True):
        v = projects[i][k]
        fields = {**v, 'repository':projects[i]['repository'], 'order':projects[i]['order'],
                  'arm':k,'public_failures':v['failures']['public'],'extra_failures':v['failures']['extra']}
        require(all(str(fields[key]) == value for key,value in row.items()), 'session CSV mismatch')
    pairs, multi = {}, {}
    for i, p in projects.items():
        pre = read('preflight-'+i+'.json')
        meta = mapping[i]
        require(meta['repo'] == p['repository'] and meta['fix'] == p['fix'] and
                meta['parent'] == p['parent'], 'upstream mapping')
        if pre['files'] >= 3 and pre['rtl_loc'] >= 1000:
            multi[i] = p
        require(p['order'] == plan['order'][i] and pre['original_equal'], 'order or preflight')
        for arm in 'AD':
            row = p[arm]
            y = audit['pairs'][i][arm]
            for m in METRICS+['passed','bound','eligible','reference_match']:
                key = {'seconds':'elapsed','passed':'tests_pass','reference_match':'exact'}.get(m,m)
                require(y[key] == row[m], 'audit disagreement')
            require(row['input'] == row['uncached']+row['cached'] and
                    row['total'] == row['input']+row['output'], 'usage')
            require(row['simulations'] == 1+int(row['bound']) and
                    row['passed'] == (row['eligible'] and row['bound'] and
                       all(row['failures'][k] == 0 for k in ('public','extra'))), 'quality')
        a, d = p['A'], p['D']
        tests = dict(repair=d['passed'] and a['eligible'], tools=d['tools']<=a['tools'],
                     seconds=d['seconds']<=a['seconds'], input=5*d['input']<=4*a['input'],
                     uncached=a['uncached']>0 and 4*d['uncached']<=3*a['uncached'])
        require(all(tests.values()) == audit['pairs'][i]['pair_numeric'], 'pair gate')
        pairs[i] = dict(gates=tests, qualified=all(tests.values()),
                        savings_pct={m:savings(a[m],d[m]) for m in METRICS})
    full = aggregate(projects)
    g = gate(full['A'],full['D'])
    require(all(g.values()) == audit['stage_numeric'], 'global gate')
    owners = {i:p['repository'].split('/')[0].lower() for i,p in projects.items()}
    def group(cond):
        return aggregate({i:p for i,p in projects.items() if cond(i,p)})
    clusters = {x:group(lambda i,p: owners[i] == x) for x in sorted(set(owners.values()))}
    dropped = {x:group(lambda i,p: owners[i] != x) for x in clusters}
    return dict(primary=primary(projects,full,dropped), cohort=full, gates=g, numeric_pass=all(g.values()), pairs=pairs,
                qualified=sum(v['qualified'] for v in pairs.values()), multi=aggregate(multi),
                multi_gates_descriptive=gate(aggregate(multi)['A'],aggregate(multi)['D']) if multi else {},
                owners=clusters, omit_owner=dropped,
                order={seq:group(lambda i,p: p['order'] == seq) for seq in ['AD','DA']},
                either_passed=group(lambda i,p: p['A']['passed'] or p['D']['passed']),
                both_passed=group(lambda i,p: p['A']['passed'] and p['D']['passed']),
                signs_by_repository=sign_test(projects.values()),
                signs_by_owner=sign_test(clusters.values()),
                note='Redacted consistency check. Primary tests adjust for two indicators. Other sign tests are descriptive. No population inference.')


if __name__ == '__main__':
    print(json.dumps(analyze(), indent=2, sort_keys=True))
