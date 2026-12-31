"""Verify the frozen three-arm trial locally. No model, shell or simulation calls."""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import shutil

from tools.v14r2.isolation import digest, save
from tools.v14r2.spectrum import encoded
from tools.v14r5.packet import SCHEMA
from tools.v15.trial_check import (LIMITS, METRICS, audit_arm, check, data, integer,
                                   isolation, number, read)
from tools.v16.score import compare, estimate
from tools.v161.repair import verified
from tools.v161.score import ARMS, COLUMNS, SIDES, binding, table
from tools.v161.trial import TASK

ROOT = Path(__file__).resolve().parents[2]
PIN = 'aef87f25cc1e69baecbb96c636de6677a5a81c801b2c9f68f7a3bf92eed8a91a'
ORDER = {'1': 'ABG', '2': 'BGA', '3': 'GAB'}


def names(order):
    check(order and list(order.items()) == [(i, s) for i, s in ORDER.items() if i in order],
          'unregistered task, order or treatment')
    return [i + a for i, arms in order.items() for a in arms]


def registration(root, projects_path):
    seal = read(root / 'seal.json', PIN)
    plan = read(root / 'plan.json', seal['plan.json'])
    order = plan['order']
    planned = names(order)
    policy = read(ROOT / 'docs/v1.7/protocol.json')
    live = policy['live']
    check(set(seal) == {'plan.json', 'answer-schema.json', *(f'preflight-{i}.json' for i in order)},
          'unexpected registration files')
    check(list(zip(live['ids'], live['order'], strict=True)) == list(ORDER.items())
          and plan['maximum'] == len(planned) <= live['max_sessions']
          and set(plan['inputs']) == set(order) and plan['model'] == live['model']
          and plan['effort'] == live['effort'] and plan['policy'] == policy
          and plan['per_arm'] == live['per_arm'] == LIMITS
          and plan['common_prompt_sha'] == sha256(TASK.encode()).hexdigest()
          and plan['coordinator'] == digest(ROOT / 'tools/v17/trial.py')
          and plan['runner'] == digest(ROOT / 'tools/v16/trial.py')
          and plan['schema'] == read(root / 'answer-schema.json', seal['answer-schema.json']) == SCHEMA,
          'trial definition drift')
    projects = read(projects_path, plan['projects'])
    cohort = read(ROOT / 'docs/v1.7/cohorts.json', plan['cohort'])
    check(cohort['projects'] == projects and cohort['stress'] == plan['stress']
          and cohort['audits']['upstream']['status']=='PASS'
          and all(plan['inputs'][i]['precheck.json'] == cohort['prechecks'][i] for i in order),
          'cohort mismatch')
    check(set(order) <= set(projects) <= set(ORDER), 'wrong projects')
    for project in projects.values():
        check(set(project) == {'repo', 'parent', 'fix', 'paths'}
              and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*', project['repo'])
              and all(re.fullmatch(r'[a-f0-9]{40}', project[k]) for k in ('parent', 'fix'))
              and project['fix'] != project['parent'] and project['paths']
              and all(not Path(p).is_absolute() and '..' not in Path(p).parts for p in project['paths']),
              'unexpected repository metadata')
    repos = {i: projects[i]['repo'] for i in order}
    check(len(set(r.casefold() for r in repos.values())) == len(order), 'duplicate repository')
    preflight = {}
    for i in order:
        name = f'preflight-{i}.json'
        pre = read(root / name, seal[name])
        isolation(pre['isolation'])
        check(pre['original_equal'] and pre['mismatches'] > 0 and set(pre['contexts']) == set('BG'),
              'invalid control')
        # Each enhanced prompt has its own digest. The historical V1.5 preflight
        # summary is not the V1.6.1 treatment.
        for ctx in pre['contexts'].values():
            check(integer(ctx['size']) and ctx['size'] > 0 and all(
                re.fullmatch(r'[0-9a-f]{64}', ctx[k]) for k in ('brief_sha', 'selection_sha')),
                'invalid treatment')
        for side in ('public', 'private'):
            bad, good = [pre['checks'][side + '_' + k] for k in ('original', 'fixed')]
            check(bad['checked'] == good['checked'] and 0 < bad['failures'] <= bad['checked']
                  and good['failures'] == 0 and 0 < bad['width'] == good['width'], 'bad replay')
        preflight[i] = pre
    return plan, repos, preflight


def _compare(groups, start, end):
    if len(groups) > 1:
        return compare(groups, start, end)
    # A single eligible project leaves no observations in a leave-one-out fold.
    group, = groups.values()
    before, after = group[start]['passed'], group[end]['passed']
    return dict(estimate=estimate([group], start, end), gained=int(after and not before),
                lost=int(before and not after), without={}, ci95=None)


def summarize(rows, preflight, repos, order):
    check([r['case'] + r['arm'] for r in rows] == names(order), 'incomplete or reordered trial')
    groups = {i: {} for i in order}
    check(set(repos) == set(preflight) == set(groups), 'project mismatch')
    for row in rows:
        i, a = row['case'], row['arm']
        check(set(row) == {*COLUMNS, *SIDES} and row['order'] == order[i]
              and row['repository'] == repos[i] and a in ARMS, 'public row mismatch')
        check(all(integer(row[k]) for k in (*METRICS[:-1], 'edits', 'bad_quotes', 'prompt_bytes', 'simulations'))
              and 0 < row['input'] == row['cached'] + row['uncached']
              and row['total'] == row['input'] + row['output'] and row['bad_quotes'] <= row['edits']
              and row['prompt_bytes'] > 0 and number(row['seconds']) and number(row['preparation'])
              and row['preparation'] <= row['seconds'], 'invalid accounting')
        check(all(type(row[k]) is bool for k in ('bound','eligible','isolated','passed'))
              and row['isolated'] and row['simulations'] == 1 + int(row['bound'])
              and row['eligible'] is (row['total'] <= LIMITS['tokens'] and row['tools'] <= LIMITS['tool_calls']
                                      and row['seconds'] <= LIMITS['wall_seconds']), 'invalid budget')
        for side, label in SIDES.items():
            ref, got = preflight[i]['checks'][label], row[side]
            check(set(got) == {'checked', 'failures', 'width', 'passed'} and integer(got['checked']),
                  'invalid measurement')
            if got['checked']:
                check(row['bound'] and (side == 'public' or row['eligible'])
                      and got['checked'] == ref['checked'] and integer(got['failures'])
                      and got['failures'] <= got['checked'] and integer(got['width']) and got['width'] > 0
                      and got['passed'] is (got['failures'] == 0 and got['width'] == ref['width']),
                      'fixture result drift')
            else:
                check(got['failures'] is None and got['width'] is None and got['passed'] is False,
                      'missing result')
        check(row['passed'] is (row['bound'] and row['eligible'] and all(row[k]['passed'] for k in SIDES)),
              'incorrect verdict')
        groups[i][a] = row
    for i, group in groups.items():
        for a in 'BG':
            check(group[a]['prompt_bytes'] - group['A']['prompt_bytes']
                  == 1 + preflight[i]['contexts'][a]['size'], 'treatment size drift')
    totals = {a: {k: sum(g[a][k] for g in groups.values())
                  for k in (*METRICS, 'passed', 'simulations')} for a in ARMS}
    effects = {a + '-to-' + b: _compare(groups, a, b) for a, b in ('AG', 'AB', 'BG')}
    gains = [effects[k + '-to-G'] for k in 'AB']
    robust = len(groups) >= 2 and all(
        e['gained'] > 0 and not e['lost']
        and all(x['repair_percentage_points'] > 0 for x in e['without'].values()) for e in gains)
    return dict(seal=PIN, rows=rows, totals=totals, effects=effects, robust_repair_gain=robust,
                all_eligible=all(r['eligible'] for r in rows), edit_errors=sum(r['bad_quotes'] for r in rows),
                identical_briefs=[i for i, pre in preflight.items()
                                  if pre['contexts']['B']['brief_sha'] == pre['contexts']['G']['brief_sha']])


def audit(root, plan, repos, preflight):
    order = plan['order']
    planned = names(order)
    check(read(root / 'started.json') == dict(seal=PIN, max_attempts=len(planned)), 'start receipt')
    closed = read(root / 'closed.json')
    check(closed.keys() == order.keys(), 'incomplete trial')
    for pattern in ('private/attempt.json', 'private/events.jsonl', 'receipt.json'):
        check({p.relative_to(root).parts[0] for p in root.glob('*/' + pattern)} == set(planned),
              'attempt count')
    seen, times, rows = set(), [], []
    for i, arms in order.items():
        task, pre = root.parent / i, preflight[i]
        for name, h in plan['inputs'][i].items():
            check(not Path(name).is_absolute() and '..' not in Path(name).parts and
                  digest(task / name) == h, 'input drift')
        group = read(root / f'pair-{i}.json', closed[i])
        check(set(group) == set(ARMS), 'missing arm')
        for a in arms:
            rec = group[a]
            check(verified(rec, pre) is rec['tests_pass'], 'fixture verdict drift')
            row = audit_arm(root, i + a, rec, plan, pre, PIN, seen, times)
            edits, errors = binding(root / (i + a), task, rec, pre, TASK)
            row.update(order=arms, repository=repos[i], edits=edits, bad_quotes=errors, isolated=True)
            public = {k: row[k] for k in COLUMNS}
            for side in SIDES:
                public[side] = dict(row[side], width=rec.get(side, {}).get('width'))
            rows.append(public)
    check(len(seen) == len(planned) and all(x < y for x, y in zip(times, times[1:])), 'order or identity')
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    arg = parser.add_mutually_exclusive_group(required=True)
    arg.add_argument('--public', type=Path)
    arg.add_argument('--trial', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    if args.public:
        check(args.out is None, 'public verification is read only')
        root = args.public
        plan, repos, pre = registration(root, root / 'projects.json')
        result = read(root / 'comparison.json')
        stats = summarize(result['rows'], pre, repos, plan['order'])
        check(encoded(stats) == encoded(result) and table(stats['rows']) == data(root / 'sessions.csv'),
              'public recount mismatch')
    else:
        check(args.out is not None, 'missing output directory')
        root = args.trial
        projects = root.parent / 'export/projects.json'
        plan, repos, pre = registration(root, projects)
        stats = summarize(audit(root, plan, repos, pre), pre, repos, plan['order'])
        args.out.mkdir(mode=0o700, parents=True)
        for name in ['seal.json', *read(root / 'seal.json', PIN)]:
            shutil.copyfile(root / name, args.out / name)
        shutil.copyfile(projects, args.out / 'projects.json')
        save(args.out / 'comparison.json', stats)
        (args.out / 'sessions.csv').write_bytes(table(stats['rows']))
    print(len(stats['rows']), 'sessions recounted', stats['totals'])


if __name__ == '__main__':
    main()
