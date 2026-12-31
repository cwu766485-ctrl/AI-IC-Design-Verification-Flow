"""Identify the exact stage at which the new hypotheses stop contributing."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from tools.v112.recount import DOC, FIRST_ROSTER, check, digest, load_group, read, recount


def verify_raw(group, rows, raw):
    """Check the public projection without running any candidate or extra test."""
    seal = read(DOC / f'{group}-seal.json')
    for uid, row in rows.items():
        path = raw / group / (uid + '.json')
        check(digest(path) == seal['decisions'][uid], 'original decision changed')
        source = read(path)
        if 'error' in row:
            check(source == row, 'error projection')
            continue
        for field in ('profile', 'accounting', 'errors', 'simulations'):
            check(row[field] == source[field], 'accounting projection')
        check(row['arms'] == source['decisions'] and
              row['channels'] == {k: len(v) for k, v in source['channels'].items()} and
              row['trials'].keys() == source['results'].keys(), 'selection projection')
        for key, trial in source['results'].items():
            edits = trial['edits']
            content = json.dumps(edits, ensure_ascii=False, sort_keys=True,
                                 separators=(',', ':'), allow_nan=False).encode()
            check(sha256(content).hexdigest() == key and row['trials'][key] == dict(
                files=len({e['file'] for e in edits}), lines=len(edits), status=trial['status'],
                errors=trial.get('wrong_bits'), simulations=trial['simulations'], tree=trial.get('tree')),
                'trial projection')


def parity(group, rows):
    receipt = read(DOC / f'{group}-parity.json')
    check(receipt['manifest'] == digest(DOC.parent / 'v1.11/solver-r3.json') and
          receipt['seal'] == digest(DOC / f'{group}-seal.json') and
          receipt['rows'].keys() == rows.keys(), 'unbound baseline audit')
    counts = Counter()
    for uid, row in rows.items():
        result = receipt['rows'][uid]
        if 'error' in row:
            check(result == dict(status='BOTH_ERROR', error=row['error']), 'unmatched baseline error')
        else:
            check(result == dict(status='MATCH', trials=True, decisions=True,
                                 attempts=len(row['arms']['A192']['attempts'])), 'baseline mismatch')
        counts[result['status']] += 1
    return counts


def flow(row, budget):
    a, d = (row['arms'][arm + str(budget)] for arm in 'AD')
    # An errored arm consumed no selection. It still contributes zero verified repairs.
    if 'error' in d or 'error' in a:
        return dict(error=d.get('error') or a.get('error'))
    structural = {key for key, kind in d['kinds'].items() if kind.startswith('structural-')}
    novel = structural - set(a['attempts'])
    public = {key for key in structural if row['trials'][key]['status'] == 'PASS'}
    selected = d['selected']
    return dict(attempted=len(structural), absent_from_baseline=len(novel),
                public_pass=len(public), new_public_pass=len(public & novel),
                selected=int(selected in structural),
                verified=int(selected in structural and all(x['passed'] for x in row['extra'][selected].values())),
                verdict=d['status'], tie=d.get('proof', {}).get('reason'))


def diagnostics(raw=None):
    recount()
    total, projects, results, receipts = Counter(), {}, {}, {}
    initial = read(DOC / 'rb-initial-qualification.json')
    for group in (*FIRST_ROSTER, 'ra', 'rb'):
        rows, ticket = load_group(DOC, group)
        total.update(parity(group, rows))
        if raw:
            verify_raw(group, rows, raw)
        for kind in ('ledger', 'parity', 'blobs'):
            path = DOC / f'{group}-{kind}.json'
            if path.exists():
                receipts[path.name] = digest(path)
        if group not in ('ra', 'rb'):
            continue
        if group == 'rb':
            check(rows.keys() == initial.keys(), 'initial roster changed')
        for uid, row in rows.items():
            name = ticket['projects'][uid]['repo']
            eligible = group != 'rb' or initial[uid]['profile'] != 'blocked'
            projects[name] = dict(generated=row['channels'].get('structural'),
                                  initial_eligible=eligible,
                                  **{f'D{n}': flow(row, n) for n in (24, 192)})
            results[name] = {key: int(eligible and bool(arm.get('selected')) and
                             all(item['passed'] for item in row['extra'][arm['selected']].values()))
                             for key, arm in row['arms'].items()}
    funnel = {}
    for cap in ('D24', 'D192'):
        funnel[cap] = {field: sum(row[cap].get(field, 0) for row in projects.values())
                       for field in ('attempted', 'absent_from_baseline', 'public_pass',
                                     'new_public_pass', 'selected', 'verified')}
    sensitivity = {key: sum(r[key] for r in results.values()) for key in next(iter(results.values()))}
    return dict(baseline_parity=dict(total), structural_by_project=projects, structural=funnel,
                replication_initial_blocked_as_zero=dict(n=len(results), passed=sensitivity),
                receipts=receipts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, help='add local verification against sealed worker outputs')
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    path = DOC / 'diagnostics.json'
    payload = (json.dumps(diagnostics(args.raw), sort_keys=True, indent=2) + '\n').encode()
    if args.write:
        with path.open('xb') as out:
            out.write(payload)
    check(path.read_bytes() == payload, 'diagnostic snapshot drift')
    print('PASS: parity, structural attribution and qualification sensitivity' +
          (' plus sealed local decisions' if args.raw else ''))


if __name__ == '__main__':
    main()
