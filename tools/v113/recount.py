"""Recount V1.13 sealed ledger outcomes using only the standard library."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import io
import json
from pathlib import Path

from tools.v112 import recount as prior
from tools.v17.stats import check, compare, mapping, number

DOC = Path(__file__).resolve().parents[2] / 'docs/v1.13'
CAPS, KEYS = prior.CAPS, prior.KEYS
GROUPS = {'natural': ('a', 'b'), 'topology': ('topology',)}
WORKER = "import sys;sys.path.insert(0,'/source');from tools.v113.worker import main;main()"

# Match the search arm contract without importing inference dependencies.
BASE = prior.REPLICATION_ARMS['D']
ARMS = dict(A=BASE, B=(*BASE, 'induction'), C=(*BASE, 'transactions'),
            D=(*BASE, 'induction', 'transactions'))
PREFIXES = {'induction': 'infer-', 'transactions': 'transfer-'}
CSV_FIELDS = ('cohort', 'group', 'project', 'id', 'variant', 'arm', 'attempts',
              'public_passes', 'status', 'kind', 'proof', 'verified', 'selected',
              'outcome', 'novel_attempts', 'novel_public_passes', 'novel_verified')
NOVEL_FIELDS = ('attempts', 'public_passes', 'verified',
                'novel_attempts', 'novel_public_passes', 'novel_verified')


def validate_row(row, ticket):
    if 'error' in row or ticket['profile'] == 'blocked':
        prior.validate_row(row, ticket, replication=True)
        return

    channels, errors = row['channels'], row['errors']
    check(not channels.keys() & errors.keys() and channels.keys() | errors.keys() == set(ARMS['D'])
          and all(prior.bounded(n, 160) for n in channels.values())
          and all(isinstance(error, str) and bool(error) for error in errors.values()),
          'arm or channel drift')

    # V1.12's replication validator takes a common channel, the B increment,
    # and the C increment. Translate the names while preserving error priority.
    compact_channels = {'resource': 0}
    compact_errors = {}
    common_error = next((errors[k] for k in BASE if k in errors), None)
    for target, source, error in (('joint', None, common_error),
                                  ('bank', 'induction', errors.get('induction')),
                                  ('structural', 'transactions', errors.get('transactions'))):
        if error is not None:
            compact_errors[target] = error
        else:
            compact_channels[target] = channels.get(source, 0)
    prior.validate_row(dict(row, channels=compact_channels, errors=compact_errors),
                       ticket, replication=True)

    accounting = row['accounting']
    check(number(row['simulations']) and all(number(a['simulations']) for a in accounting.values()),
          'invalid simulation count')
    trajectories = {}
    for arm, required in ARMS.items():
        if arm not in accounting:
            continue
        decisions = tuple(row['arms'][f'{arm}{cap}'] for cap in CAPS)
        active = tuple(k for k in required if k not in BASE and channels[k])
        trajectory = (decisions, accounting[arm])
        check(trajectories.setdefault(active, trajectory) == trajectory,
              'shared trajectory drift')
        for channel, prefix in PREFIXES.items():
            if channel not in active:
                check(not any(kind.startswith(prefix)
                              for decision in decisions for kind in decision.get('kinds', {}).values()),
                      'attempt from inactive channel')


def load_group(doc, group):
    check(group in ('a', 'b', 'topology'), 'unknown group')
    preflight = doc / f'{group}-preflight.json'
    seal_path = doc / f'{group}-seal.json'
    ticket, seal = prior.read(preflight), prior.read(seal_path)
    ledger = prior.read(doc / f'{group}-ledger.json')
    expected = {name: prior.digest(path) for name, path in (
        ('preflight', preflight), ('baseline', doc / 'baseline.json'), ('audit', doc / 'audit.json'),
        ('solver', doc / 'solver.json'), ('protocol', doc / 'protocol.json'))}
    expected['launcher'] = sha256(WORKER.encode()).hexdigest()
    decisions = seal['decisions']
    check(ledger['seal'] == prior.digest(seal_path) and seal == dict(expected, decisions=decisions)
          and all(prior.matches(prior.HEX, h) for h in decisions.values()), f'{group} receipt drift')
    rows, projects = ledger['rows'], ticket['projects']
    files = ticket['files']
    check(bool(rows) and rows.keys() == ticket['checks'].keys() == projects.keys() == decisions.keys()
          and all(prior.matches(prior.UID, uid) for uid in rows)
          and all(prior.safe_path(path) and prior.matches(prior.HEX, h) for path, h in files.items()),
          f'{group} incomplete roster or invalid file signature')
    for uid, row in rows.items():
        control = ticket['checks'][uid]
        if control['profile'] != 'blocked':
            benches = {files.get(f'{uid}/{suite}/bench.sv') for suite in prior.SUITES}
            check(None not in benches and len(benches) == len(prior.SUITES),
                  f'{group}/{uid} invalid benchmarks')
        try:
            validate_row(row, control)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f'{group}/{uid} {exc}') from exc
    return rows, ticket


def case_result(tag, group, uid, info, row, ticket, key):
    arm = row.get('arms', {}).get(key, {})
    baseline = row.get('arms', {}).get('A' + key[1:], {})
    kinds, selected = arm.get('kinds', {}), arm.get('selected')
    replays = row.get('extra', {}).get(selected, {})
    verified = bool(selected) and all(replay['passed'] for replay in replays.values())
    status = arm.get('status', arm.get('error', row.get('error')))
    if 'error' in row:
        outcome = 'preflight_blocked' if status == 'PREFLIGHT_BLOCKED' else 'worker_error'
    elif 'error' in arm:
        outcome = 'channel_error' if any(k in row['errors'] for k in ARMS[key[0]]) else 'arm_error'
    elif verified:
        outcome = 'verified'
    elif selected:
        if any('error' in r for r in replays.values()):
            outcome = 'extra_error'
        elif any(replay['width'] != ticket['checks'][name]['width'] for name, replay in replays.items()):
            outcome = 'extra_width_drift'
        else:
            outcome = 'extra_mismatch'
    else:
        outcome = 'ambiguous_public_pass' if status == 'AMBIGUOUS' else 'no_public_pass'

    public = {h for h in kinds if row['trials'][h]['status'] == 'PASS'}
    comparable = 'attempts' in baseline and 'attempts' in arm
    novel = kinds.keys() - set(baseline['attempts']) if comparable else set()
    report = dict(cohort=tag, group=group, project=info['repo'], id=uid,
                  variant=info.get('variant', ''), arm=key, attempts=len(kinds),
                  public_passes=len(public), status=status, kind=kinds.get(selected, ''),
                  proof=arm.get('proof', {}).get('status', ''), verified=int(verified),
                  selected=selected or '', outcome=outcome,
                  novel_attempts=len(novel) if comparable else '',
                  novel_public_passes=len(novel & public) if comparable else '',
                  novel_verified=int(verified and selected in novel) if comparable else '')
    channels = {}
    for channel, prefix in PREFIXES.items():
        sourced = {h for h, kind in kinds.items() if kind.startswith(prefix)}
        channels[channel] = dict(zip(NOVEL_FIELDS, (
            len(sourced), len(sourced & public), int(verified and selected in sourced),
            len(sourced & novel), len(sourced & novel & public),
            int(verified and selected in sourced & novel))))
    return report, kinds, channels


def summarize(tag, groups, inputs, writer):
    cases = {}
    for group in groups:
        rows, ticket = inputs[group]
        for uid, row in rows.items():
            check(uid not in cases, 'case repeated across groups')
            cases[uid] = (group, ticket['projects'][uid], row, ticket['checks'][uid])

    paired = tag == 'topology'
    if paired:
        check(all(info['kind'] == 'synthetic' for _, info, _, _ in cases.values()),
              'invalid synthetic provenance')
        _, pairs = mapping([dict(id=uid, family=prior.repository(info['repo']),
                                 pair=prior.repository(info['repo']), variant=info['variant'])
                            for uid, (_, info, _, _) in cases.items()])
    else:
        check(all(info['kind'] == 'natural' for _, info, _, _ in cases.values()),
              'invalid natural provenance')
        pairs = {uid: (prior.owner(info['repo']), (uid,)) for uid, (_, info, _, _) in cases.items()}
        check(len({owner for owner, _ in pairs.values()}) == len(pairs), 'repeated natural owner')

    scores, flags, deltas = {}, {}, {}
    for key in KEYS:
        counts, outcomes, statuses, kinds, verified_kinds = (Counter() for _ in range(5))
        attribution = {channel: Counter(dict.fromkeys(NOVEL_FIELDS, 0)) for channel in PREFIXES}
        by_id = {}
        for uid, (group, info, row, ticket) in sorted(cases.items()):
            result, attempted, channels = case_result(tag, group, uid, info, row, ticket, key)
            writer.writerow(result)
            by_id[uid] = bool(result['verified'])
            outcomes[result['outcome']] += 1
            statuses[result['status']] += 1
            kinds.update(attempted.values())
            if result['verified']:
                verified_kinds[result['kind']] += 1
            counts.update({name: result[name] for name in NOVEL_FIELDS if result[name] != ''})
            counts['selected'] += bool(result['selected'])
            counts['novel_comparable_representations'] += result['novel_attempts'] != ''
            for channel, totals in channels.items():
                attribution[channel].update(totals)

        flags[key] = {case: all(by_id[uid] for uid in ids) for case, (_, ids) in pairs.items()}
        score = dict(passed=sum(flags[key].values()), selected=counts['selected'],
                     **{name: counts[name] for name in NOVEL_FIELDS if name != 'verified'},
                     verified_representations=counts['verified'],
                     novel_comparable_representations=counts['novel_comparable_representations'],
                     rejected_on_extra=counts['selected'] - counts['verified'],
                     arm_errors=outcomes['channel_error'] + outcomes['arm_error'],
                     status=dict(statuses), outcomes=dict(outcomes), attempts_by_kind=dict(kinds),
                     verified_by_kind=dict(verified_kinds), new_channels=attribution)
        if paired:
            named_only = anonymous_only = both = 0
            for _, (named, anonymous) in pairs.values():
                has_name, no_name = by_id[named], by_id[anonymous]
                named_only += has_name and not no_name
                anonymous_only += no_name and not has_name
                both += has_name and no_name
            score['naming'] = dict(named=named_only + both, anonymous=anonymous_only + both,
                                   named_only=named_only, anonymous_only=anonymous_only,
                                   discordant=named_only + anonymous_only,
                                   named_minus_anonymous_pp=100 * (named_only - anonymous_only) / len(pairs))
        scores[key] = score

    for cap in CAPS:
        for a, b in ('DA', 'BA', 'CA', 'DB', 'DC', 'BC'):
            deltas[f'{a}{b}{cap}'] = compare(pairs, flags[f'{a}{cap}'], flags[f'{b}{cap}'])
    for arm in ARMS:
        deltas[f'{arm}192_vs_{arm}24'] = compare(pairs, flags[f'{arm}192'], flags[f'{arm}24'])

    rows = [row for _, _, row, _ in cases.values()]
    result = dict(n=len(pairs), representations=len(rows), arms=scores, deltas=deltas,
                  proposals={k: sum(row.get('channels', {}).get(k, 0) for row in rows) for k in ARMS['D']},
                  channel_errors={k: sum(k in row.get('errors', {}) for row in rows) for k in ARMS['D']},
                  recorded_public_simulations=sum(row.get('simulations', 0) for row in rows),
                  blocked=sum(row.get('error') == 'PREFLIGHT_BLOCKED' for row in rows),
                  worker_errors=sum('error' in row and row['error'] != 'PREFLIGHT_BLOCKED' for row in rows))
    if not paired:
        primary = deltas['DA192']
        leave_one = primary['min_leave_one_family_out_pp']
        statistical_gate = (len(pairs) >= 8 and primary['wins'] >= 2 and primary['losses'] == 0
                            and leave_one is not None and leave_one > 0)
        result.update(statistical_gate=statistical_gate,
                      stronger_statistical_evidence=statistical_gate
                      and primary['family_sign']['exact_two_sided_p'] < .05)
    return result


def recount(doc=DOC):
    inputs, seen = {}, set()
    for groups in GROUPS.values():
        for group in groups:
            rows, ticket = load_group(doc, group)
            check(not seen & rows.keys(), 'case repeated across groups')
            seen.update(rows)
            inputs[group] = (rows, ticket)

    buf = io.StringIO()
    writer = csv.DictWriter(buf, CSV_FIELDS, lineterminator='\n')
    writer.writeheader()
    report = {tag: summarize(tag, groups, inputs, writer) for tag, groups in GROUPS.items()}
    return json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + '\n', buf.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='regenerate the published summary and CSV')
    args = parser.parse_args(argv)
    try:
        report, cases = recount(DOC)
        for name, content in (('summary.json', report), ('cases.csv', cases)):
            path = DOC / name
            if args.write:
                path.write_bytes(content.encode())
            else:
                check(path.read_bytes() == content.encode(), f'{name} snapshot drift')
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(1, f'Verification failed: {exc}\n')
    print('PASS: V1.13 sealed ledger, cohort statistics, and snapshots')


if __name__ == '__main__':
    main()
