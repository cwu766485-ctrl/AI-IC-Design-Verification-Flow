"""Offline paired-trial audit. No model calls, commands, prompts, patches or RTL replay.

Only event metadata and numeric results are exported. Validation is checked
against both preflight outcome digests, without reading the additional tests.
A public recount verifies the arithmetic, not the underlying provider receipt.
"""
import argparse
from hashlib import sha256
import json
from math import comb, isfinite
from pathlib import Path
import re
from statistics import median

ORDER = {'1': 'AD', '2': 'DA', '3': 'DA', '4': 'AD', '5': 'AD', '6': 'DA'}
NAMES = [i + a for i, order in ORDER.items() for a in order]
LIMITS = dict(tokens=500000, tool_calls=50, simulations=2, wall_seconds=600)
METRICS = ('input', 'uncached', 'cached', 'output', 'total', 'tools', 'seconds')
STAGES = ('launch', 'first_event', 'first_response', 'last_event', 'exit', 'validated')


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def number(v):
    return type(v) in (int, float) and isfinite(v) and v >= 0


def integer(v):
    return type(v) is int and v >= 0


def data(path):
    check(path.is_file() and not path.is_symlink(), 'missing or linked input')
    return path.read_bytes()


def read(path, pin=None):
    raw = data(path)
    if pin is not None:
        check(sha256(raw).hexdigest() == pin, 'artifact digest mismatch')
    return json.loads(raw)


def isolation(s):
    check(s['status'] == 'PASS' and s['input_read'] and not s['input_write']
          and s['output_write'] and len(s['forbidden_read']) >= 9 and not any(s['forbidden_read'])
          and not s['credential_env'] and not s['loopback_access'], 'isolation failed')


def meter(path, rec, seen):
    """Recompute unique shell calls and usage without retaining command arguments or output."""
    check(path.is_file() and not path.is_symlink(), 'missing event stream')
    h, turns, threads, starts, ends = sha256(), [], [], set(), set()
    usage, count = None, 0
    with path.open('rb') as f:
        for raw in f:
            h.update(raw)
            event = json.loads(raw)
            count += 1
            kind = event['type']
            check(usage is None, 'trailing event')
            if kind == 'thread.started':
                threads.append(event['thread_id'])
            elif kind.startswith('turn.'):
                turns.append(kind)
                if kind == 'turn.completed':
                    usage = event['usage']
            elif kind in ('item.started', 'item.completed', 'item.updated'):
                item = event['item']
                if item['type'] == 'command_execution':
                    if kind != 'item.updated':
                        ids = starts if kind == 'item.started' else ends
                        uid = item['id']
                        check(isinstance(uid, str) and uid and uid not in ids, 'duplicate command event')
                        ids.add(uid)
                else:
                    check(item['type'] in ('agent_message', 'reasoning', 'todo_list', 'error'),
                          'unsupported tool')
    check(count == rec['event_count'] and h.hexdigest() == rec['event_sha'], 'events changed')
    check(turns == ['turn.started', 'turn.completed'] and isinstance(usage, dict), 'incomplete turn')
    check(threads == [rec['session_id']] and isinstance(threads[0], str)
          and threads[0] and threads[0] not in seen, 'reused or missing session')
    seen.add(threads[0])
    check(starts <= ends and len(ends) == rec['tool_calls'], 'tool count')
    keys = ('input_tokens', 'cached_input_tokens', 'output_tokens')
    check(all(integer(usage[k]) and usage[k] == rec[k] for k in keys), 'usage drift')
    n, c, o = (usage[k] for k in keys)
    check(n > 0 and c <= n, 'invalid input cache')
    return dict(input=n, cached=c, uncached=n-c, output=o, total=n+o, tools=len(ends))


def validation(result, fixed):
    if 'error' in result:
        check('failures' not in result, 'ambiguous result')
        return dict(checked=0, failures=None, passed=False)
    n, bad = result['checked'], result['failures']
    check(integer(n) and n == fixed['checked'] > 0 and integer(bad) and bad <= n, 'check count')
    check(re.fullmatch('[0-9a-f]{64}', result['outcomes']) and
          (result['outcomes'] == fixed['outcomes']) == (bad == 0), 'verification digest')
    return dict(checked=n, failures=bad, passed=bad == 0 and result['width'] == fixed['width'])


def audit_arm(root, name, rec, plan, pre, seal, seen, times):
    i, a = name
    base = root/name
    private = base/'private'
    check(not base.is_symlink() and not private.is_symlink(), 'linked arm')
    attempt = read(private/'attempt.json')
    receipt = read(base/'receipt.json')
    check(all(rec[k] == v for k, v in receipt.items()), 'pair and receipt disagree')
    check(all(receipt[k] == v for k, v in attempt.items() if k not in ('command', 'time')),
          'attempt and receipt disagree')
    check(number(attempt['time']), 'bad launch time')
    times.append(attempt['time'])
    command = attempt['command']
    check('--ephemeral' in command and command[command.index('-m')+1] == plan['model'] == rec['model']
          and rec['effort'] == plan['effort'] and
          f'model_reasoning_effort="{plan["effort"]}"' in command, 'model or effort changed')
    check(rec['seal'] == seal and rec['project'] == i and rec['arm'] == a, 'wrong arm')
    check(rec['metered'] and rec['intact'] and rec['exit_code'] == 0, 'service or input failure')
    isolation(rec['isolation'])
    raw = pre['checks']['public_original']
    check(rec['original_failures'] == raw['failures'] > 0 and rec['width'] == raw['width']
          and rec['public_inputs']['trace.tsv'] == pre['trace_sha'], 'observation mismatch')
    sealed = plan['inputs'][i]
    public = {k.removeprefix('public/'): v for k, v in sealed.items() if k.startswith('public/')}
    challenge = sha256(b'{"instructions":"Return a source-bound RTL correction."}').hexdigest()
    public.update({'spec.md': sealed['spec.md'], 'challenge.json': challenge, 'trace.tsv': pre['trace_sha']})
    check(rec['public_inputs'] == public, 'public input digest mismatch')
    usage = meter(private/'events.jsonl', rec, seen)
    seconds, prep, end = (rec[k] for k in ('end_to_end_seconds', 'preparation_seconds', 'event_end_seconds'))
    check(all(map(number, [seconds, prep, end])) and prep <= end <= seconds
          and round(seconds, 3) == rec['wall_clock_seconds'], 'inconsistent timing')
    timeline = {k: rec.get('timeline', {}).get(k) for k in STAGES}
    elapsed = [v for v in timeline.values() if v is not None]
    check(all(map(number, elapsed)) and elapsed == sorted(elapsed)
          and all(v <= seconds+0.001 for v in elapsed), 'invalid timeline')
    bound = rec['bound']
    check(type(bound) is bool and rec['simulation_count'] == 1 + int(bound), 'simulation budget')
    eligible = (usage['total'] <= LIMITS['tokens'] and usage['tools'] <= LIMITS['tool_calls']
                and seconds <= LIMITS['wall_seconds'] and not rec['budget_violation'])
    check(rec['eligible'] is eligible, 'eligibility mismatch')
    check(not bound or (end < 585 and usage['total'] <= LIMITS['tokens']
                        and usage['tools'] <= LIMITS['tool_calls']), 'patch after cutoff')
    checks = {}
    for key, control in [('public', 'public_fixed'), ('extra', 'private_fixed')]:
        if bound and (key == 'public' or eligible):
            checks[key] = validation(rec[key], pre['checks'][control])
        else:
            check(key not in rec, 'validation outside budget')
            checks[key] = dict(checked=0, failures=None, passed=False)
    if bound:
        check(isinstance(rec['candidate'], str) and re.fullmatch('[0-9a-f]{64}', rec['candidate']),
              'candidate identity')
        if 'matches_reference' in rec:
            check((rec['candidate'] == pre['checks']['public_fixed']['tree']) is rec['matches_reference'],
                  'reference mismatch')
    passed = eligible and bound and all(v['passed'] for v in checks.values())
    check(rec['tests_pass'] is passed, 'quality mismatch')
    return dict(case=i, arm=a, order=ORDER[i], **usage, seconds=seconds, preparation=prep,
                timeline=timeline, prompt_bytes=rec['prompt_bytes'],
                eligible=eligible, bound=bound, passed=passed,
                simulations=rec['simulation_count'], **checks)


def savings(a, d):
    return round(100*(a-d)/a, 4) if a else None


def aggregate(pairs):
    if not pairs:
        return None
    groups = list(pairs.values())
    totals = {a: {k: sum(p[a][k] for p in groups) for k in (*METRICS, 'passed', 'simulations')}
              for a in 'AD'}
    for a in 'AD':
        for side in ('public', 'extra'):
            totals[a][side + '_checked'] = sum(p[a][side]['checked'] for p in groups)
    lower, med = {}, {}
    for k in METRICS:
        lower[k] = sum(p['D'][k] < p['A'][k] for p in groups)
        values = [savings(p['A'][k], p['D'][k]) for p in groups if p['A'][k]]
        med[k] = round(median(values), 4) if values else None
    return dict(ids=list(pairs), **totals, lower_D=lower, median_savings_pct=med,
                savings_pct={k: savings(totals['A'][k], totals['D'][k]) for k in METRICS})


def summarize(rows):
    """Reconstruct the preregistered R6 numerical gates from redacted records."""
    check([r['case'] + r['arm'] for r in rows] == NAMES, 'unexpected pair order or count')
    pairs = {i: {} for i in ORDER}
    for r in rows:
        check(r['order'] == ORDER[r['case']] and all(integer(r[k]) for k in METRICS[:-1])
              and number(r['seconds']) and r['input'] == r['cached'] + r['uncached'] > 0
              and r['input'] + r['output'] == r['total'], 'invalid metrics')
        check(all(type(r[k]) is bool for k in ('passed', 'bound', 'eligible'))
              and r['simulations'] == 1+int(r['bound']), 'invalid qualification')
        for side in ('public', 'extra'):
            x = r[side]
            check(integer(x['checked']) and (x['failures'] is None or
                  (integer(x['failures']) and x['failures'] <= x['checked']))
                  and (not x['passed'] or x['checked'] > 0 and x['failures'] == 0), 'check result')
        check(r['passed'] == (r['eligible'] and r['bound'] and r['public']['passed']
                              and r['extra']['passed']), 'quality drift')
        pairs[r['case']][r['arm']] = r
    for pair in pairs.values():
        check(pair['A']['repository'] == pair['D']['repository'], 'pairing drift')
    full = aggregate(pairs)
    a, d = full['A'], full['D']
    stage = {k: a[k] > 0 and d[k]*100 <= a[k]*(100-target)
             for k, target in [('input', 40), ('uncached', 25), ('tools', 30), ('seconds', 20)]}
    stage['repair'] = d['passed'] >= max(1, a['passed'])
    details = {}
    for i, pair in pairs.items():
        a, d = pair['A'], pair['D']
        gates = dict(repair=d['passed'] and a['eligible'], tools=d['tools'] <= a['tools'],
                     seconds=d['seconds'] <= a['seconds'], input=5*d['input'] <= 4*a['input'],
                     uncached=a['uncached'] > 0 and 4*d['uncached'] <= 3*a['uncached'])
        details[i] = dict(gates=gates, qualified=all(gates.values()),
                          savings_pct={k: savings(a[k], d[k]) for k in METRICS})
    owners = {i: p['A']['repository'].split('/')[0].lower() for i, p in pairs.items()}
    dropped = {key: aggregate({i: p for i, p in pairs.items() if owners[i] != key})
               for key in sorted(set(owners.values()))}
    primary = {}
    n = len(pairs)
    for k in ('total', 'seconds'):
        wins = full['lower_D'][k]
        p = sum(comb(n, i) for i in range(wins, n+1))/2**n
        gates = dict(all_eligible=all(r['eligible'] for r in rows),
                     non_regression=all(not pair['A']['passed'] or pair['D']['passed']
                                        for pair in pairs.values()),
                     distinct_owners=len(dropped) == n, total_lower=full['D'][k] < full['A'][k],
                     median_lower=(full['median_savings_pct'][k] or 0) > 0,
                     leave_one_out=all(x is not None and x['D'][k] < x['A'][k] for x in dropped.values()),
                     directional_sign=p <= .025)
        primary[k] = dict(gates=gates, passed=all(gates.values()), wins=wins, pairs=n,
                          one_sided_p=p, threshold=.025)
    return dict(cohort=full, gates=stage, numeric_pass=all(stage.values()), primary=primary,
                qualified=sum(d['qualified'] for d in details.values()), pairs=details,
                either_passed=aggregate({i: p for i, p in pairs.items()
                                         if p['A']['passed'] or p['D']['passed']}),
                both_passed=aggregate({i: p for i, p in pairs.items()
                                       if p['A']['passed'] and p['D']['passed']}),
                omit_owner=dropped, order={order: aggregate({i: p for i, p in pairs.items()
                                           if ORDER[i] == order}) for order in ('AD', 'DA')})


def audit(root, pin, projects=None):
    check(re.fullmatch('[a-f0-9]{64}', pin), 'bad seal')
    seal = read(root/'seal.json', pin)
    check({'plan.json', *(f'preflight-{i}.json' for i in ORDER)} <= seal.keys(), 'missing preflight')
    for name, h in seal.items():
        check(Path(name).name == name and sha256(data(root/name)).hexdigest() == h, 'preflight drift')
    plan = read(root/'plan.json')
    check(plan['order'] == ORDER and plan['maximum'] == len(NAMES)
          and plan['per_arm'] == LIMITS, 'trial parameters')
    mapping = read(projects or root.parent/'export/projects.json', plan['projects'])
    check(mapping.keys() == ORDER.keys(), 'project scope')
    check(read(root/'started.json') == dict(max_attempts=len(NAMES), seal=pin), 'not started')
    closed = read(root/'closed.json')
    check(closed.keys() == ORDER.keys(), 'incomplete trial')
    for pattern in ('private/attempt.json', 'private/events.jsonl', 'receipt.json'):
        actual = {p.relative_to(root).parts[0] for p in root.glob('*/'+pattern)}
        check(actual == set(NAMES), 'wrong trial size')
    seen, times, rows = set(), [], []
    for i, order in ORDER.items():
        pre = read(root/f'preflight-{i}.json')
        isolation(pre['isolation'])
        check(pre['original_equal'] and pre['mismatches'] > 0, 'invalid preflight')
        for side in ('public', 'private'):
            bad, good = [pre['checks'][side+'_'+k] for k in ('original', 'fixed')]
            check(bad['checked'] == good['checked'] and 0 < bad['failures'] <= bad['checked']
                  and good['failures'] == 0 and bad['width'] == good['width'], 'control failure')
        pair = read(root/f'pair-{i}.json', closed[i])
        check(pair.keys() == set('AD') and pair['A']['public_inputs'] == pair['D']['public_inputs']
              and pair['A']['first'] == pair['D']['first'], 'pair inputs differ')
        check(pair['D']['prompt_bytes'] - pair['A']['prompt_bytes'] == pre['bytes'] + 1,
              'treatment size drift')
        repo = mapping[i]['repo']
        check(re.fullmatch(r'[\w.-]+(?:/[\w.-]+)?', repo), 'unexpected repository')
        for a in order:
            row = audit_arm(root, i+a, pair[a], plan, pre, pin, seen, times)
            rows.append(dict(row, repository=repo))
    check(len(seen) == len(NAMES) and all(a < b for a, b in zip(times, times[1:])), 'launch order')
    return dict(scope='Offline audit, no execution. Directional tests describe this cohort only.',
                seal=pin, distinct_sessions=len(seen), sessions=rows, summary=summarize(rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', nargs='?', type=Path)
    parser.add_argument('--seal')
    parser.add_argument('--projects', type=Path)
    parser.add_argument('--public', type=Path)
    args = parser.parse_args()
    if args.public:
        report = read(args.public)
        summary = summarize(report['sessions'])
        check(summary == report['summary'], 'public recount mismatch')
        print(json.dumps(summary, sort_keys=True, indent=2))
    else:
        if not args.trial or not args.seal:
            parser.error('provide trial directory and --seal, or --public')
        print(json.dumps(audit(args.trial, args.seal, args.projects), sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
