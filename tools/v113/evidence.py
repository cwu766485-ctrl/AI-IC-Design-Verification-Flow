"""Offline integrity checks for the scored and delivered solvers, controls and disclosures."""
import argparse
from collections import Counter
import csv
import io
import json
from pathlib import Path

from tools.v112.recount import check, digest, read
from tools.v113.guard import controls, screening, GROUPS
from tools.v113.recount import DOC, KEYS, recount
from tools.v113.rename_audit import audit as rename_audit, signature
from tools.v113.snapshot import ROOT, frozen


def code():
    old = read(DOC.parent / 'v1.12/solver-r2.json')
    for name, change in read(DOC.parent / 'v1.12/delivery.json')['sources'].items():
        check(old[name] == change['scored'], 'historical solver drift')
        old[name] = change['delivered']
    new = read(DOC / 'solver.json')
    check(old == read(DOC / 'baseline.json') and old.items() <= new.items() and
          set(new) - set(old) == {'tools/v113/' + x + '.py' for x in
          ('__init__', 'worker', 'induction', 'transactions', 'search')}, 'inference boundary')
    for name, expected in new.items():
        frozen(name, expected)
    check(read(DOC / 'delivery.json')['rescored'] is False, 'unscored maintenance')
    return dict(baseline=len(old), scored=len(new))


def originals(raw, group, rows):
    for uid, row in rows.items():
        sources = []
        for folder, kind in (('run', 'seal'), ('control', 'control')):
            receipt = DOC / f'{group}-{kind}.json'
            path = raw / folder / group
            check(digest(path / 'seal.json') == digest(receipt) and
                  digest(path / (uid + '.json')) == read(receipt)['decisions'][uid],
                  'sealed original changed')
            sources.append(read(path / (uid + '.json')))
        a, b = sources
        if 'error' in row:
            check(a == b == row == dict(error='PREFLIGHT_BLOCKED'), 'invalid exclusion')
            continue
        check(a['inputs'] == b['inputs'] and
              all(a[f]['A' + cap] == b[f]['D' + cap] for f in ('decisions', 'strict')
                  for cap in ('24', '192')) and
              all(a['results'][h] == b['results'][h] for h in b['decisions']['D192']['attempts']),
              'independent control drift')
        check(row['arms'] == a['decisions'] and all(a[k] == row[k] for k in
              ('errors', 'accounting', 'simulations', 'profile')) and
              row['channels'] == {k: len(v) for k, v in a['channels'].items()} and
              row['trials'].keys() == a['results'].keys(), 'decision projection drift')
        for h, trial in a['results'].items():
            edits = trial['edits']
            check(signature(edits) == h and row['trials'][h] == dict(
                  lines=len(edits), files=len({e['file'] for e in edits}), status=trial['status'],
                  errors=trial.get('wrong_bits'), simulations=trial['simulations'],
                  tree=trial.get('tree')), 'trial projection drift')


def matched(report, rows):
    pairs = read(DOC / 'audit.json')['pairs']
    check(report['seal_sha256'] == digest(DOC / 'topology-seal.json') and
          report['pairs'].keys() == pairs.keys(), 'unbound paired report')
    counts = {key: Counter(comparable=0, same_order=0, same_measurements=0) for key in KEYS}
    for repo, pair in report['pairs'].items():
        ids = [pairs[repo][k] for k in ('named', 'anonymous')]
        check(pair['ids'] == ids and pair['arms'].keys() == set(KEYS) and
              len({r['stimulus_sha256'] for r in pair['stimuli'].values()}) == 3, 'pair mismatch')
        for key, arm in pair['arms'].items():
            attempts = [rows[i]['arms'][key]['attempts'] for i in ids]
            check(arm['attempted_sha256'] == [signature(v) for v in attempts] and
                  arm['attempts'] == list(map(len, attempts)), 'unbound paired attempts')
            if arm['comparable']:
                counts[key].update(comparable=1, same_order=int(arm['same_order']),
                                   same_measurements=int(len(set(arm['canonical_trials_sha256'])) == 1))
    check(report['counts'] == counts, 'paired counts drift')
    return report['counts']


def sensitivity(raw, tickets, rows):
    alpha = read(DOC / 'alpha.json')
    check(alpha['protocol'] == digest(DOC / 'alpha-protocol.json') and
          alpha['transform'] == digest(ROOT / 'tools/v113/frozen/alpha.py.txt') and
          alpha['seals'] == {g: digest(DOC / f'{g}-seal.json') for g in ('a', 'b')} and
          alpha['solver'] == digest(DOC / 'solver.json') and
          alpha['rows'].keys() == tickets.keys(), 'alpha binding drift')
    counts = Counter()
    for uid, r in alpha['rows'].items():
        status = r['status']
        check(status in ('PREFLIGHT_BLOCKED', 'MEASURED', 'ERROR') and
              (status == 'PREFLIGHT_BLOCKED') == (tickets[uid]['profile'] == 'blocked'),
              'renaming roster')
        counts[status] += 1
        if status != 'MEASURED':
            continue
        check(r['identifiers'] > 0 and r['arms'].keys() == set(KEYS), 'missing transformation')
        if raw:
            check(digest(raw / 'alpha' / (uid + '.json')) == r['decision'] and
                  {p.name: digest(p) for p in (raw / 'alpha' / uid).iterdir()} == r['public'],
                  'alpha raw drift')
        for key, t in r['arms'].items():
            seq = rows[uid]['arms'][key]['attempts']
            check(t['original'] == len(seq) and t['same_order'] == (signature(seq) == t['normalized'])
                  and 0 <= t['common'] <= min(len(seq), t['renamed']) and t['renamed'] <= int(key[1:])
                  and (not t['same_outcomes'] or t['same_order']), 'alpha trajectory drift')
            if key == 'D192':
                if not seq and not t['renamed']:
                    counts['both_empty'] += 1
                else:
                    counts['nonempty'] += 1
                    for metric in ('same_order', 'same_outcomes', 'same_decision'):
                        counts[metric] += t[metric]
    return dict(counts)


def audit(raw=None):
    report, table = recount()
    check((DOC / 'summary.json').read_bytes() == report.encode() and
          (DOC / 'cases.csv').read_bytes() == table.encode(), 'snapshot mismatch')
    stats = json.loads(report)
    records = list(csv.DictReader(io.StringIO(table)))
    checks, history, score = {}, {}, {}
    for g in GROUPS:
        rows = read(DOC / f'{g}-ledger.json')['rows']
        parity = read(DOC / f'{g}-parity.json')['rows']
        for i, row in rows.items():
            if 'error' not in row:
                check(parity[i]['attempts'] == len(row['arms']['A192']['attempts']), 'control count')
        if raw:
            originals(raw, g, rows)
        if g == 'topology':
            renamed = read(DOC / 'rename.json')
            paired = matched(renamed, rows)
            if raw:
                check(renamed == rename_audit(raw), 'raw paired evidence drift')
        else:
            checks.update(read(DOC / f'{g}-preflight.json')['checks'])
            history.update(rows)
    for k in KEYS:
        score[k] = sum(int(r['verified']) for r in records if r['arm'] == k and
                       r['cohort'] == 'natural' and checks[r['id']]['profile'] == 'strict')
    usable = sum(t['profile'] == 'strict' for t in checks.values())
    clean = all(not v['worker_errors'] and not any(v['channel_errors'].values()) and
                not any(a['arm_errors'] for a in v['arms'].values()) for v in stats.values())
    natural = stats['natural']
    stamps = {p.name: digest(p) for p in sorted(DOC.glob('*.json'))
              if p.name not in ('evidence.json', 'tests.json')}
    return dict(code=code(), lineage=screening(), baseline_control=controls(),
                natural_eligible=dict(n=usable, verified=score),
                synthetic_rename=paired, historical_rename=sensitivity(raw, checks, history),
                no_worker_or_arm_errors=clean, primary_pass=clean and natural['statistical_gate'],
                strong_pass=clean and natural['stronger_statistical_evidence'], receipts=stamps)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--raw', type=Path, help='also validate local sealed raw decisions and paired edits')
    p.add_argument('--write', action='store_true')
    args = p.parse_args()
    result = audit(args.raw)
    path = DOC / 'evidence.json'
    if args.write:
        check(args.raw is not None, 'raw evidence required for publication')
        path.write_text(json.dumps(result, sort_keys=True, indent=2) + '\n')
    else:
        check(read(path) == result, 'evidence drift')
    print('Integrity PASS. Cross-project gate:', 'PASS' if result['primary_pass'] else 'FAIL')


if __name__ == '__main__':
    main()
