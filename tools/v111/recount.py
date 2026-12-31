"""Recompute all paired outcomes from redacted ledgers using the standard library."""
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path

from tools.v17.stats import check, compare, mapping, HEX, number

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT/'docs/v1.11'
CAPS = (24, 192)
KEYS = {a+str(n) for n in CAPS for a in 'ABCD'}


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_pair(plain, semantic, trials, budget):
    if 'error' in plain:
        check(semantic == plain and set(plain) == {'error'}, 'asymmetric error')
        return []
    tried = plain['attempts']
    check(len(tried) == len(set(tried)) <= budget and set(plain['kinds']) == set(tried)
          and number(plain['proxy_pairs']) and plain['proxy_pairs'] <= 64, 'budget')
    passed = [k for k in tried if trials[k]['status'] == 'PASS']
    size = min((trials[h]['lines'] for h in passed), default=0)
    best = [k for k in passed if trials[k]['lines'] == size]
    status = 'UNKNOWN' if not passed else 'UNIQUE' if len(best) == 1 else 'AMBIGUOUS'
    selected = best[0] if len(best) == 1 else None
    check((plain['status'], plain['selected'], plain['passing']) == (status, selected, len(passed)),
          'inconsistent strict verdict')
    if len(best) > 1:
        proof = semantic['proof']
        check(proof['members'] == best and proof['candidates'] == len(best) and
              proof['status'] in ('PROVED','DISTINCT','UNKNOWN'), 'partial or invalid proof')
        if proof['status'] == 'PROVED':
            steps = proof['proofs']
            check(0 < len(steps) == proof['sites'] <= 8 and
                  all(p['equivalent'] is True and p['evaluations'] > 0 and p['method'] in
                      ('RELATIONAL_CUTPOINTS','COMPLETE_FOUR_STATE_DOMAIN','COMPLETE_POINTWISE_DOMAIN',
                       'COMPLETE_FOUR_STATE_NEXT_STATE') for p in steps), 'incomplete proof')
            selected, status = best[0], 'EQUIVALENT'
    else:
        check('proof' not in semantic, 'unexpected proof')
    check((semantic['status'], semantic['selected'], semantic['passing']) ==
          (status, selected, len(passed)), 'unjustified selection')
    return tried


def validate_row(row, ticket):
    if ticket['profile'] == 'blocked':
        check(row == {'error':'PREFLIGHT_BLOCKED'}, 'blocked case changed')
        return
    check(ticket['probe_agreement'] is True and set(ticket['checks']) == {'public','private','stress'}
          and all(0 < v['original_errors'] <= v['points'] and v['fixed_errors'] == 0
                  for v in ticket['checks'].values()), 'invalid controls')
    if 'error' in row:
        check(set(row) == {'error'}, 'mixed worker failure')
        return
    arms, trials = row['arms'], row['trials']
    check(row['profile'] == ticket['profile'] and set(arms) == KEYS and 0 <= row['joint'] <= 160,
          'roster drift')
    scope = set()
    for a,b in [('A','B'),('C','D')]:
        short, full = [validate_pair(arms[a+str(n)], arms[b+str(n)], trials, n) for n in CAPS]
        check(short == full[:len(short)], 'non-nested budgets')
        scope.update(full)
        if 'error' not in arms[a+'192']:
            cost = row['accounting'][a]
            check(cost['simulations'] == 1 + sum(trials[h]['simulations'] for h in full)
                  and cost['proxy']['single'] <= 192 and cost['proxy']['fit'] <= 10 and
                  all(0 <= n <= 160 for n in cost['generation'].values()), 'cost drift')
    check(scope == set(trials) and row['simulations'] == 1 + sum(t['simulations'] for t in trials.values()),
          'trial union drift')
    for h,t in trials.items():
        check(HEX.fullmatch(h) and 1 <= t['files'] <= t['lines'] <= 8 and t['simulations'] in (0,1)
              and (t['status'] != 'PASS' or (t['errors'] == 0 and t['simulations'] == 1
                   and HEX.fullmatch(t['tree']))), 'trial metadata')
    check(set(row['extra']) == {d['selected'] for d in arms.values() if d.get('selected')},
          'missing or substituted patch')
    for replay in row['extra'].values():
        check(set(replay) == {'private','stress'}, 'extra scope')
        for name,t in replay.items():
            pre = ticket['checks'][name]
            if 'error' in t:
                check(t['passed'] is False, 'failed verification counted')
                continue
            check(t['checked'] == pre['points'] and t['original_failed'] == pre['original_errors']
                  and 0 <= t['mismatches'] <= t['checked'] and HEX.fullmatch(t['outcomes'])
                  and t['passed'] is (t['mismatches'] == 0 and t['width'] == pre['width']), 'extra verdict')


def load_group(doc, group):
    ticket_path = doc/(group+'-preflight.json')
    ticket = read(ticket_path)
    seal_path = doc/(group+'-seal.json')
    seal = read(seal_path)
    ledger = read(doc/(group+'-ledger.json'))
    code = {'replication':'solver-r2.json', 'transfer':'solver-r3.json'}.get(group, 'solver.json')
    protocol = group+'-protocol.json' if group in ('replication','transfer') else 'protocol.json'
    check(ledger['seal'] == digest(seal_path) and seal['preflight'] == digest(ticket_path)
          and seal['solver'] == digest(doc/code) and seal['protocol'] == digest(doc/protocol)
          and all(HEX.fullmatch(h) for h in seal['decisions'].values()), 'unbound receipt')
    rows = ledger['rows']
    check(rows.keys() == ticket['checks'].keys() == ticket['projects'].keys() == seal['decisions'].keys(),
          'incomplete cohort')
    for uid,row in rows.items():
        validate_row(row, ticket['checks'][uid])
    if group == 'transfer':
        check(all(p['kind'] == 'synthetic' for p in ticket['projects'].values()),
              'invalid transfer cohort')
    elif group == 'replication':
        folder = ROOT/'tools/v111/fixtures/replication'
        plan = folder/'FROZEN.sha256'
        entries = dict(line.split('  ', 1)[::-1] for line in plan.read_text().splitlines())
        check(entries.pop('replication.py') == digest(folder/'replication.py') and
              entries == {'data/'+k:v for k,v in ticket['files'].items()} and
              digest(plan) == read(doc/'replication-qualification.json')['freeze'], 'replication drift')
        check(all(p['kind'] == 'synthetic' for p in ticket['projects'].values()),
              'invalid replication cohort')
    elif group == 'control':
        base = ROOT/'tools/v111/fixtures/control'
        frozen = read(base/'freeze.json')
        check(frozen['files'] == ticket['files'] and digest(base/'controls.py') == frozen['recipe'],
              'control fixture drift')
    else:
        audit = read(doc/'audit.json')
        check(ticket['files'] == audit['files'][group], 'lineage drift')
        blobs = read(doc/(group+'-blobs.json'))
        for uid, info in ticket['projects'].items():
            check(info['kind'] == 'natural' and info['parent'] != info['fix'] and
                  audit['projects'][uid] == dict(info, group=group, lineage=info['repo'].casefold()),
                  'historical project changed')
            for revision, sub in [('parent','public'),('fix','private/rtl')]:
                for path in info['paths']:
                    check(blobs[uid][revision][path]['sha256'] ==
                          ticket['files'][uid+'/'+sub+'/'+Path(path).name], 'blob mismatch')
    return rows, {i:r['repo'] for i,r in ticket['projects'].items()}


def summarize(tag, cases, names, writer):
    pairs = mapping(names)[1]
    scores, flags, deltas = {}, {}, {}
    for key in sorted(KEYS):
        counts, flags[key] = Counter(), {}
        attempts = submitted = joint = 0
        for uid,repo in sorted(names.items()):
            row = cases[uid]
            arm = row.get('arms', {}).get(key, {})
            traj = row.get('arms', {}).get(('A' if key[0] in 'AB' else 'C')+key[1:], {})
            h = arm.get('selected')
            kind = traj.get('kinds', {}).get(h, '')
            state = arm.get('status', arm.get('error', row.get('error', 'ERROR')))
            n = len(traj.get('attempts', []))
            ok = bool(h) and all(x['passed'] for x in row['extra'][h].values())
            flags[key][uid] = ok
            counts[state] += 1
            submitted += bool(h)
            attempts += n
            joint += int(ok and kind.startswith('joint-'))
            writer.writerow([tag,repo,uid,key,n,arm.get('passing',0),state,kind,
                             arm.get('proof',{}).get('status',''),int(ok),h or ''])
        scores[key] = dict(arm_errors=sum('error' in v.get('arms', {}).get(key, {}) for v in cases.values()),
                           passed=sum(flags[key].values()), attempts=attempts,
                           selected=submitted, rejected_on_extra=submitted-sum(flags[key].values()),
                           status=dict(counts), joint_successes=joint)
    for n in CAPS:
        for pair in ('DA','BA','CA','DC','DB'):
            result = compare(pairs, flags[pair[0]+str(n)], flags[pair[1]+str(n)])
            deltas[pair+str(n)] = result
    primary = deltas['DA192']
    gain = primary['wins'] >= 2 and not primary['losses'] and primary['min_leave_one_family_out_pp'] > 0
    return dict(n=len(names), arms=scores, deltas=deltas, distributed_gain=gain,
                stronger_evidence=gain and primary['family_sign']['exact_two_sided_p'] < .05,
                joint_proposed=sum(v.get('joint',0) for v in cases.values()),
                recorded_public_simulations=sum(v.get('simulations',0) for v in cases.values()),
                worker_errors=sum('error' in v and v['error'] != 'PREFLIGHT_BLOCKED' for v in cases.values()))


def paired_transfer(doc, writer):
    rows, names = load_group(doc, 'transfer')
    base = ROOT/'tools/v111/fixtures/transfer'
    files = read(base/'freeze.json')
    ticket = read(doc/'transfer-preflight.json')
    check(files.pop('transfer.py') == digest(base/'transfer.py') and
          files == {'data/'+k:v for k,v in ticket['files'].items()}, 'transfer drift')
    eligibility = read(doc/'transfer-qualification.json')
    check(eligibility['cases'] == ticket['checks'] and set(eligibility['pairs']) == set(names.values())
          and all(x['qualified'] and x['equivalent'] for x in eligibility['pairs'].values()),
          'non-equivalent inputs')
    cases = [dict(id=uid, variant=info['variant'], family=info['repo'], pair=info['repo'])
             for uid, info in ticket['projects'].items()]
    pairs = mapping(cases)[1]
    check(len(pairs) == 4, 'unexpected topology count')
    arms, flags = {}, {}
    for a in sorted(KEYS):
        flags[a] = {}
        outcomes = Counter()
        for project, (_, variants) in sorted(pairs.items()):
            result = []
            for uid, label in zip(variants, ('named','anonymous'), strict=True):
                row = rows[uid]
                arm = row.get('arms',{}).get(a,{})
                trajectory = row.get('arms',{}).get(('A' if a[0] in 'AB' else 'C')+a[1:], {})
                h = arm.get('selected')
                ok = bool(h) and all(v['passed'] for v in row['extra'][h].values())
                result.append(ok)
                outcomes[label] += ok
                kind = trajectory.get('kinds',{}).get(h,'')
                writer.writerow(['transfer-'+label,project,uid,a,len(trajectory.get('attempts',[])),
                                 arm.get('passing',0),arm.get('status', arm.get('error', row.get('error'))),
                                 kind, arm.get('proof',{}).get('status',''), int(ok), h or ''])
            flags[a][project] = all(result)
            outcomes['paired'] += all(result)
            outcomes['discordant'] += result[0] != result[1]
        arms[a] = dict(outcomes)
    return dict(topologies=len(pairs), representations=len(rows), arms=arms,
                joint_proposed=sum(v.get('joint',0) for v in rows.values()),
                recorded_public_simulations=sum(v.get('simulations',0) for v in rows.values()),
                paired_deltas={k+str(n):compare(pairs, flags[k[0]+str(n)], flags[k[1]+str(n)])
                               for k in ('DA','BA','CA','DC','DB') for n in CAPS})


def recount(doc=DOC):
    frozen = read(doc/'solver.json')
    updates = read(doc/'delivery.json')['overrides']
    check(set(updates) <= set(frozen) and frozen | updates == read(doc/'solver-r2.json'),
          'unbound delivery')
    delivered = read(doc/'solver-r3.json')
    check(frozen.keys() == delivered.keys(), 'solver scope')
    for path, value in delivered.items():
        check(digest(ROOT/path) == value, 'delivered source changed')
    audit = read(doc/'audit.json')
    n = len(audit['projects'])
    counts = audit['checks']['history']['counts']
    check(len(audit['checks']) == 1 + n*(n-1)//2 and counts['development'] == 166
          and counts['test_owners'] == counts['test_clusters'] == counts['test'] == n
          and audit['ownership']['status'] == 'PASS' and not audit['ownership']['findings']
          and all(x['status'] == 'PASS' and not x['review'] and not x['blocking']
                  for x in audit['checks'].values()), 'independence')
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator='\n')
    writer.writerow(['cohort','project','id','arm','attempts','public_passes','status','kind',
                     'proof','verified','selected'])
    summary = {}
    for tag, groups in [('natural', ('a','b')), ('synthetic', ('control',)),
                        ('replication', ('replication',))]:
        cases, names = {}, {}
        for group in groups:
            rows, projects = load_group(doc, group)
            check(not cases.keys() & rows.keys(), 'repeated case')
            cases.update(rows)
            names.update(projects)
        if tag == 'natural':
            check(names.keys() == audit['projects'].keys(), 'missing owner')
        summary[tag] = summarize(tag, cases, names, writer)
    summary['paired_transfer'] = paired_transfer(doc, writer)
    return json.dumps(summary, indent=2, sort_keys=True)+'\n', buf.getvalue()


if __name__ == '__main__':
    report, table = recount()
    check(report == (DOC/'summary.json').read_text() and table == (DOC/'cases.csv').read_text(),
          'summary or CSV drift')
    print('PASS: decision, budget, proof scope, lineage and extra-suite recount')
