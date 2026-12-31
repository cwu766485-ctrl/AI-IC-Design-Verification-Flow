"""Offline receipt audit for the fixed A/B/G trial. Never simulates or contacts a model."""
import argparse
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil

from tools.v14r2.isolation import digest, save
from tools.v14r2.spectrum import encoded
from tools.v14r5.packet import identity
from tools.v15.trial_check import (LIMITS, METRICS, audit_arm, check, data, integer, isolation,
                                  number, read)
from tools.v16.score import compare, quoted_errors
from tools.v161.repair import apply_answer, verified

DOC = Path(__file__).resolve().parents[2] / 'docs/v1.6.1'
POLICY = read(DOC / 'protocol.json')
PIN = '5f2f327609cf90c11a30f611ba777dd5f226585b8e59afd9df54b9bb13b3bf3b'
ORDER = {'1': 'ABG', '2': 'BGA', '4': 'GAB'}
NAMES = [i + arm for i, order in ORDER.items() for arm in order]
ARMS = 'ABG'
SIDES = {'public': 'public_fixed', 'extra': 'private_fixed'}
COLUMNS = ('case', 'repository', 'arm', 'order', 'eligible', 'bound', 'passed', *METRICS,
           'preparation', 'prompt_bytes', 'simulations', 'edits', 'bad_quotes', 'isolated')


def repository(i):
    return POLICY['sources'][int(i) - 1].split('@')[0]


def summarize(rows, controls):
    """Only include whitelisted, numeric receipt fields and fixed identifiers in public data."""
    check([r['case'] + r['arm'] for r in rows] == NAMES, 'wrong session order or number')
    groups = {i: {} for i in ORDER}
    for row in rows:
        i, arm = row['case'], row['arm']
        check(set(row) == {*COLUMNS, *SIDES} and i in ORDER and arm in ORDER[i]
              and row['order'] == ORDER[i] and row['repository'] == repository(i),
              'non-public or unexpected row')
        check(all(integer(row[k]) for k in (*METRICS[:-1], 'prompt_bytes', 'simulations',
                                           'edits', 'bad_quotes'))
              and 0 < row['input'] == row['uncached'] + row['cached']
              and row['total'] == row['input'] + row['output']
              and row['bad_quotes'] <= row['edits'] and row['prompt_bytes'] > 0, 'usage')
        check(all(type(row[k]) is bool for k in ('bound', 'eligible', 'passed', 'isolated'))
              and row['isolated'] and number(row['seconds']) and number(row['preparation'])
              and row['preparation'] <= row['seconds'] and row['simulations'] == 1 + int(row['bound']),
              'inconsistent receipt')
        check(not row['eligible'] or (row['seconds'] <= LIMITS['wall_seconds']
              and row['total'] <= LIMITS['tokens'] and row['tools'] <= LIMITS['tool_calls']
              and row['simulations'] <= LIMITS['simulations']), 'budget')
        for side, key in SIDES.items():
            ref, outcome = controls[i]['checks'][key], row[side]
            check(set(outcome) == {'checked', 'failures', 'width', 'passed'}
                  and integer(outcome['checked']), 'non-public or invalid result')
            if outcome['checked']:
                check(row['bound'] and (side == 'public' or row['eligible'])
                      and outcome['checked'] == ref['checked'] and integer(outcome['failures'])
                      and outcome['failures'] <= outcome['checked']
                      and integer(outcome['width']) and outcome['width'] > 0
                      and outcome['passed'] is (outcome['failures'] == 0 and
                                                outcome['width'] == ref['width']), 'fixture outcome')
            else:
                check(outcome['failures'] is None and outcome['width'] is None
                      and outcome['passed'] is False, 'missing measurement')
        check(row['passed'] is (row['eligible'] and row['bound']
                                and all(row[k]['passed'] for k in SIDES)), 'verdict')
        groups[i][arm] = row
    for i, group in groups.items():
        for a in 'BG':
            check(group[a]['prompt_bytes'] - group['A']['prompt_bytes']
                  == 1 + controls[i]['contexts'][a]['size'], 'context size drift')
    totals = {arm: {k: sum(g[arm][k] for g in groups.values())
                    for k in (*METRICS, 'passed', 'simulations')} for arm in ARMS}
    effects = {a + '-to-' + b: compare(groups, a, b) for a, b in ('AG', 'AB', 'BG')}
    return dict(seal=PIN, rows=rows, totals=totals, effects=effects,
                all_eligible=all(r['eligible'] for r in rows),
                edit_errors=sum(r['bad_quotes'] for r in rows),
                identical_briefs=[i for i, pre in controls.items()
                                  if pre['contexts']['B']['brief_sha'] == pre['contexts']['G']['brief_sha']])


def table(rows):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    fields = [(s, k) for s in SIDES for k in ('checked', 'failures', 'width', 'passed')]
    writer.writerow([*COLUMNS, *(s + '_' + k for s, k in fields)])
    for row in rows:
        writer.writerow([*(row[k] for k in COLUMNS), *(row[s][k] for s, k in fields)])
    return out.getvalue().encode()


def binding(base, task, rec, pre, task_text):
    folder = base / 'work/bundle/input'
    check(rec['public_inputs'] == {f.name: digest(f) for f in folder.iterdir()}, 'inputs changed')
    lines = data(folder / 'trace.tsv').decode().splitlines()[1:]
    values = [tuple(int(k, 16) for k in line.split('\t')[1:3]) for line in lines]
    bad = [k for k, (x, y) in enumerate(values) if x != y]
    check(len(lines) == pre['public'] and len(bad) == pre['mismatches'] and bad[0] == rec['first'],
          'common failures')
    x, y = values[bad[0]]
    common = task_text.encode() + b'\n' + encoded(dict(checkpoints=len(lines), failures=len(bad),
                                                      first=bad[0], observed=x, expected=y))
    raw = data(base / 'private/prompt.txt')
    check(sha256(raw).hexdigest() == rec['prompt_sha'] and len(raw) == rec['prompt_bytes'],
          'prompt drift')
    if rec['arm'] == 'A':
        check(raw == common, 'native treatment')
    else:
        expected = pre['contexts'][rec['arm']]
        check(raw.startswith(common + b'\n') and len(raw) == len(common) + 1 + expected['size']
              and sha256(raw[len(common) + 1:]).hexdigest() == expected['brief_sha'], 'treatment drift')
    answer = read(base / 'private/answer.json')
    messages = [e['item']['text'] for line in data(base / 'private/events.jsonl').splitlines()
                if (e := json.loads(line))['type'] == 'item.completed'
                and e['item']['type'] == 'agent_message']
    check(messages and json.loads(messages[-1]) == answer, 'provider answer drift')
    if rec['bound']:
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / 'copy'
            shutil.copytree(task / 'public', target)
            check(apply_answer(target, answer) == rec['candidate'] == identity(base / 'public-check'),
                  'different patch')
        for side, src in [('public-check', 'public'), ('extra', 'private')]:
            if side == 'extra' and not rec['eligible']:
                continue
            check(identity(base / side) == rec['candidate'] and all(
                digest(base / side / n) == digest(task / src / n) for n in ('case.json', 'bench.sv')),
                'verification fixture drift')
    return len(answer['edits']), quoted_errors(task / 'public', answer)


def controls(root):
    seal = read(root / 'seal.json', PIN)
    check(set(seal) == {'plan.json', 'answer-schema.json', *(f'preflight-{i}.json' for i in ORDER)},
          'scope')
    trial = {}
    for i in ORDER:
        name = f'preflight-{i}.json'
        pre = read(root / name, seal[name])
        isolation(pre['isolation'])
        check(pre['original_equal'] and pre['mismatches'] > 0
              and pre['contexts']['B']['brief_sha'] == pre['brief_sha']
              and pre['contexts']['B']['selection_sha'] == pre['selection_sha']
              and set(pre['contexts']) == set('BG'), 'invalid control')
        for side in ('public', 'private'):
            bad, good = [pre['checks'][side + '_' + k] for k in ('original', 'fixed')]
            check(bad['checked'] == good['checked'] and 0 < bad['failures'] <= bad['checked']
                  and good['failures'] == 0 and bad['width'] == good['width'], 'bad replay')
        trial[i] = pre
    return trial


def audit(root, preflight):
    from tools.v161.trial import TASK
    seal = read(root / 'seal.json', PIN)
    plan = read(root / 'plan.json', seal['plan.json'])
    check(plan['order'] == ORDER and plan['maximum'] == 9 and plan['per_arm'] == LIMITS
          and plan['model'] == 'gpt-6.2-sol' and plan['effort'] == 'medium'
          and plan['policy'] == POLICY and plan['common_prompt_sha'] == sha256(TASK.encode()).hexdigest()
          and plan['coordinator'] == digest(Path(__file__).with_name('trial.py'))
          and plan['runner'] == digest(DOC.parents[1] / 'tools/v16/trial.py')
          and plan['schema'] == read(root / 'answer-schema.json', seal['answer-schema.json']),
          'trial definition drift')
    projects = read(root.parent / 'export/projects.json', plan['projects'])
    check(read(root / 'started.json') == dict(seal=PIN, max_attempts=9), 'start receipt')
    closed = read(root / 'closed.json')
    check(closed.keys() == ORDER.keys(), 'incomplete trial')
    for pattern in ('private/attempt.json', 'private/events.jsonl', 'receipt.json'):
        check({p.relative_to(root).parts[0] for p in root.glob('*/' + pattern)} == set(NAMES),
              'wrong attempt count')
    seen, times, rows = set(), [], []
    for i, order in ORDER.items():
        task, pre = root.parent / i, preflight[i]
        check(projects[i]['repo'] + '@' + projects[i]['fix'] == POLICY['sources'][int(i)-1],
              'project drift')
        for name, h in plan['inputs'][i].items():
            check(digest(task / name) == h, 'input drift')
        group = read(root / f'pair-{i}.json', closed[i])
        check(set(group) == set(ARMS), 'arm scope')
        for arm in order:
            rec = group[arm]
            check(verified(rec, pre) is rec['tests_pass'], 'fixture verdict differs')
            row = audit_arm(root, i + arm, rec, plan, pre, PIN, seen, times)
            edits, errors = binding(root / (i + arm), task, rec, pre, TASK)
            row.update(order=order, repository=repository(i), edits=edits, bad_quotes=errors,
                       isolated=True)
            public = {k: row[k] for k in COLUMNS}
            for side in SIDES:
                public[side] = dict(row[side], width=rec.get(side, {}).get('width'))
            rows.append(public)
    check(len(seen) == 9 and all(x < y for x, y in zip(times, times[1:])), 'order or identity')
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    arg = parser.add_mutually_exclusive_group(required=True)
    arg.add_argument('--public', type=Path, help='recount only the redacted scores and CSV')
    arg.add_argument('--trial', type=Path, help='verify a completed private trial')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if args.public:
        check(args.out is None, 'public mode is read only')
        records = read(args.public / 'comparison.json')
        stats = summarize(records['rows'], controls(args.public))
        check(encoded(stats) == encoded(records), 'summary mismatch')
        check(table(stats['rows']) == data(args.public / 'sessions.csv'), 'CSV mismatch')
    else:
        check(args.out is not None, 'missing output directory')
        preflight = controls(args.trial)
        stats = summarize(audit(args.trial, preflight), preflight)
        args.out.mkdir(mode=0o700, parents=True)
        # Preflight controls are sealed before the first model attempt. No private
        # submissions, command arguments, raw events, session IDs or paths are copied.
        for name in ('seal.json', *(f'preflight-{i}.json' for i in ORDER)):
            shutil.copyfile(args.trial / name, args.out / name)
        save(args.out / 'comparison.json', stats)
        (args.out / 'sessions.csv').write_bytes(table(stats['rows']))
    print(len(stats['rows']), 'sessions recounted', stats['totals'])


if __name__ == '__main__':
    main()
