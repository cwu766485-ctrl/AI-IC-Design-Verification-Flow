"""Recount paired outcomes from published V1.12 evidence using only the standard library."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import io
from itertools import combinations
import json
from pathlib import Path, PurePosixPath
import re

from tools.v112.snapshot import scored_source
from tools.v17.stats import HEX, check, compare, mapping, number

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / 'docs/v1.12'
CAPS = (24, 192)
FIRST_ROSTER = {'a': 5, 'b': 5, 'challenge': 4, 'topology': 14, 'development': 8}
KEYS = tuple(f'{arm}{cap}' for cap in CAPS for arm in 'ABCD')
SUITES = {'public', 'private', 'stress'}
EXTRA = SUITES - {'public'}
SHA = re.compile(r'[0-9a-f]{40}')
UID = re.compile(r'[0-9a-f]{16}')
REPO = re.compile(r'[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+')
LOCAL_METHODS = {'RELATIONAL_CUTPOINTS', 'COMPLETE_FOUR_STATE_DOMAIN', 'COMPLETE_POINTWISE_DOMAIN'}
NEXT_STATE = 'COMPLETE_FOUR_STATE_NEXT_STATE'
ORIGINAL_ARMS = {'A': ('joint',), 'B': ('joint', 'bank'), 'C': ('joint', 'resource'),
                 'D': ('joint', 'bank', 'resource')}
REPLICATION_ARMS = {'A': ('joint',), 'B': ('joint', 'bank', 'resource'),
                    'C': ('joint', 'structural'), 'D': ('joint', 'bank', 'resource', 'structural')}


def read(path):
    def unique_fields(pairs):
        obj = dict(pairs)
        check(len(obj) == len(pairs), f'duplicate field in {path.name}')
        return obj

    return json.loads(path.read_bytes(), object_pairs_hook=unique_fields)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def bounded(value, limit):
    return number(value) and value <= limit


def repository(name):
    check(matches(REPO, name) and all(part not in ('.', '..') for part in name.split('/')),
          'invalid repository')
    return name.casefold().removesuffix('.git')


def owner(name):
    return repository(name).partition('/')[0]


def safe_path(name):
    path = PurePosixPath(name)
    return bool(path.parts) and path.as_posix() == name and not path.is_absolute() and '..' not in path.parts


def validate_solver(doc, replication=False):
    file = 'solver-r2.json' if replication else 'solver.json'
    manifest = read(doc / file)
    if replication:
        original = read(doc / 'solver.json')
        check(original.items() <= manifest.items() and
              {'tools/v112/replica.py', 'tools/v112/structural.py'} <= manifest.keys() - original.keys(),
              'replication changed the original solver or omitted its new modules')
    else:
        check('tools/v112/worker.py' in manifest and 'tools/v112/search.py' in manifest,
              'missing original solver')
    for path, expected in manifest.items():
        source = scored_source(path, expected)
        check(safe_path(path) and source.resolve().is_relative_to(ROOT) and
              not source.is_symlink() and matches(HEX, expected) and digest(source) == expected,
              f'{file} source drift for {path}')


def validate_proof(proof, best, trials):
    status = proof['status']
    check(proof['members'] == best and proof['candidates'] == len(best) and
          type(proof['version']) is int and proof['version'] in (1, 2) and
          status in ('PROVED', 'DISTINCT', 'UNKNOWN') and isinstance(proof['reason'], str) and
          bool(proof['reason']), 'incomplete tie proof')
    if status == 'UNKNOWN':
        return False
    steps = proof['proofs']
    version = proof['version']
    check(len(best) <= 24 and 0 < len(steps) == proof['sites'] <= 8 and
          all(type(step['equivalent']) is bool and number(step['evaluations']) and
              step['evaluations'] > 0 for step in steps), 'incomplete proof steps')
    if version == 1:
        check(proof['reason'] == 'COMPARED_LOCAL_SEMANTICS' and
              proof['sites'] == trials[best[0]]['lines'] and
              all(step['method'] in LOCAL_METHODS for step in steps), 'invalid local proof')
    else:
        check(proof['reason'] == 'COMPARED_NEXT_STATE' and len(steps) == 1 and
              steps[0]['method'] == NEXT_STATE and type(steps[0]['ordered_writes_equal']) is bool and
              (status != 'PROVED' or steps[0]['ordered_writes_equal']), 'invalid next-state proof')
    check((status == 'PROVED') is all(step['equivalent'] for step in steps), 'inconsistent tie proof')
    return status == 'PROVED'


def validate_arm(arm, trials, budget):
    tried, kinds = arm['attempts'], arm['kinds']
    check(isinstance(tried, list) and len(tried) == len(set(tried)) <= budget and
          set(tried) == kinds.keys() <= trials.keys() and
          all(isinstance(kind, str) and bool(kind) for kind in kinds.values()) and
          number(arm['blocked']) and bounded(arm['proxy_pairs'], 64), 'attempt budget or signature drift')
    passed = [h for h in tried if trials[h]['status'] == 'PASS']
    least = min((trials[h]['lines'] for h in passed), default=0)
    best = [h for h in passed if trials[h]['lines'] == least]
    selected = None
    if len(best) > 1:
        check('proof' in arm, 'missing proof for tied candidates')
        status = 'AMBIGUOUS'
        if validate_proof(arm['proof'], best, trials):
            status, selected = 'EQUIVALENT', best[0]
    else:
        check('proof' not in arm, 'unexpected proof')
        status, selected = ('UNIQUE', best[0]) if best else ('UNKNOWN', None)
    check(number(arm['passing']) and (arm['status'], arm['selected'], arm['passing']) ==
          (status, selected, len(passed)), 'unjustified selection')
    return tried


def validate_extra(extra, selected, checks):
    check(extra.keys() == selected, 'missing or substituted extra verification')
    for replays in extra.values():
        check(replays.keys() == EXTRA, 'extra verification scope')
        for name, replay in replays.items():
            if 'error' in replay:
                check(replay.keys() == {'passed', 'error'} and replay['passed'] is False
                      and bool(replay['error']) and isinstance(replay['error'], str),
                      'failed verification counted')
                continue
            pre = checks[name]
            check(replay['checked'] == pre['points'] and replay['original_failed'] == pre['original_errors']
                  and bounded(replay['mismatches'], replay['checked'])
                  and number(replay['width']) and replay['width'] > 0
                  and matches(HEX, replay['outcomes'])
                  and replay['passed'] is (replay['mismatches'] == 0 and replay['width'] == pre['width']),
                  'inconsistent extra verdict')


def validate_row(row, ticket, *, replication=False):
    if ticket['profile'] == 'blocked':
        check(row == {'error': 'PREFLIGHT_BLOCKED'}, 'blocked case changed')
        return
    check(ticket['profile'] in ('strict', 'forward', 'separate') and
          ticket['probe_agreement'] is True and ticket['checks'].keys() == SUITES and
          number(ticket['forward_errors']) and (ticket['forward_errors'] > 0) == (ticket['profile'] == 'forward')
          and all(number(v['original_errors']) and 0 < v['original_errors'] <= v['points']
                  and number(v['points']) and number(v['width']) and v['width'] > 0 and
                  type(v['fixed_errors']) is int and v['fixed_errors'] == 0
                  for v in ticket['checks'].values()), 'invalid preflight controls')
    if 'error' in row:
        check(row.keys() == {'error'} and isinstance(row['error'], str) and
              row['error'] not in ('', 'PREFLIGHT_BLOCKED'), 'invalid worker failure')
        return

    arms, trials, channels, errors = (row[name] for name in ('arms', 'trials', 'channels', 'errors'))
    needed = REPLICATION_ARMS if replication else ORIGINAL_ARMS
    check(row['profile'] == ticket['profile'] and set(arms) == set(KEYS) and
          not channels.keys() & errors.keys() and channels.keys() | errors.keys() == set(needed['D'])
          and all(bounded(count, 160) for count in channels.values()) and
          all(isinstance(error, str) and bool(error) for error in errors.values()), 'arm or channel drift')
    public = ticket['checks']['public']
    bit_limit = public['points'] * public['width']
    for h, trial in trials.items():
        status, count = trial['status'], trial['simulations']
        check(matches(HEX, h) and number(trial['files']) and number(trial['lines']) and
              1 <= trial['files'] <= trial['lines'] <= 8 and bounded(count, 1),
              'invalid trial signature or scope')
        if status == 'REJECTED':
            check((count, trial['tree'], trial['errors']) == (0, None, None), 'rejected trial metadata')
        else:
            check(count == 1 and matches(HEX, trial['tree']), 'invalid trial tree')
            if status in ('PASS', 'FAIL'):
                check(bounded(trial['errors'], bit_limit) and (status == 'PASS') == (trial['errors'] == 0),
                      'inconsistent public result')
            else:
                check(isinstance(status, str) and bool(status) and trial['errors'] is None,
                      'failed trial metadata')

    scope, successful = set(), set()
    for name, required in needed.items():
        short, full = (arms[f'{name}{cap}'] for cap in CAPS)
        problem = next((errors[channel] for channel in required if channel in errors), None)
        if problem is not None:
            check(short == full == {'error': problem}, 'lost channel failure')
        elif 'error' in full or 'error' in short:
            check(short == full and full.keys() == {'error'} and
                  isinstance(full['error'], str) and bool(full['error']) and
                  row['accounting'][name]['simulations'] == 1, 'inconsistent arm error')
            successful.add(name)
        else:
            first = validate_arm(short, trials, CAPS[0])
            last = validate_arm(full, trials, CAPS[1])
            check(first == last[:CAPS[0]] and all(short['kinds'][h] == full['kinds'][h] for h in first)
                  and short['proxy_pairs'] <= full['proxy_pairs'] and short['blocked'] <= full['blocked'],
                  'non-nested budgets')
            scope.update(last)
            successful.add(name)
            check(row['accounting'][name]['simulations'] == 1 + sum(trials[h]['simulations'] for h in last),
                  'per-arm simulation count drift')
    check(row['accounting'].keys() == successful and scope == trials.keys() and
          row['simulations'] == 1 + sum(trial['simulations'] for trial in trials.values()),
          'trial union or accounting drift')
    for cost in row['accounting'].values():
        proxy = cost['proxy']
        check(bounded(proxy['single'], 192) and bounded(proxy['fit'], 10) and
              bounded(proxy['invalid'], 256) and all(bounded(n, 160) for n in cost['generation'].values()),
              'generation or proxy accounting drift')
    validate_extra(row['extra'], {a['selected'] for a in arms.values() if a.get('selected')}, ticket['checks'])


def load_group(doc, group):
    preflight = doc / f'{group}-preflight.json'
    seal_path = doc / f'{group}-seal.json'
    ticket = read(preflight)
    seal = read(seal_path)
    ledger = read(doc / f'{group}-ledger.json')
    replication = group in ('ra', 'rb')
    solver = 'solver-r2.json' if replication else 'solver.json'
    protocol = 'replication-protocol.json' if replication else 'protocol.json'
    worker = 'replica' if replication else 'worker'
    launcher = f"import sys;sys.path.insert(0,'/source');from tools.v112.{worker} import main;main()"
    check(ledger['seal'] == digest(seal_path) and seal['preflight'] == digest(preflight) and
          seal['solver'] == digest(doc / solver) and seal['protocol'] == digest(doc / protocol) and
          seal['launcher'] == sha256(launcher.encode()).hexdigest() and
          all(matches(HEX, h) for h in seal['decisions'].values()), f'{group} receipt drift')
    rows, projects = ledger['rows'], ticket['projects']
    check(bool(rows) and len(rows) == FIRST_ROSTER.get(group, len(rows)) and
          rows.keys() == ticket['checks'].keys() == projects.keys() == seal['decisions'].keys()
          and all(matches(UID, '0'+uid if group == 'rb' else uid) for uid in rows) and
          all(safe_path(path) and matches(HEX, value) for path, value in ticket['files'].items()),
          f'{group} incomplete roster or invalid file signature')
    for uid, row in rows.items():
        control = ticket['checks'][uid]
        if control['profile'] != 'blocked':
            benches = {ticket['files'].get(f'{uid}/{suite}/bench.sv') for suite in SUITES}
            check(None not in benches and len(benches) == len(SUITES), f'{group}/{uid} invalid benchmarks')
        try:
            validate_row(row, control, replication=replication)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f'{group}/{uid} {exc}') from exc
    return rows, ticket


def validate_blobs(blobs, ticket):
    check(blobs.keys() == ticket['projects'].keys(), 'incomplete historical blobs')
    for uid, info in ticket['projects'].items():
        paths = info['paths']
        check(info['kind'] == 'natural' and matches(SHA, info['parent']) and
              matches(SHA, info['fix']) and info['parent'] != info['fix'] and
              paths and all(safe_path(p) for p in paths) and
              len({PurePosixPath(p).name for p in paths}) == len(paths), 'invalid historical identity')
        metadata = blobs[uid]
        for revision, scope in (('parent', 'public'), ('fix', 'private/rtl')):
            check(metadata[revision].keys() == set(paths), 'incomplete historical blob paths')
            for path in paths:
                blob = metadata[revision][path]
                check(matches(SHA, blob['blob']) and number(blob['bytes']) and blob['bytes'] > 0 and
                      blob['sha256'] == ticket['files'][f'{uid}/{scope}/{PurePosixPath(path).name}'],
                      'historical blob mismatch')
        for path in paths:
            a, b = (metadata[rev][path] for rev in ('parent', 'fix'))
            check((a['blob'] == b['blob']) == (a == b) and
                  (a['sha256'] == b['sha256']) == (a == b), 'inconsistent historical blob')
        check(metadata['parent'] != metadata['fix'], 'no historical source change')


def opaque(label):
    payload = json.dumps(['row', label], separators=(',', ':'), sort_keys=True).encode()
    return sha256(payload).hexdigest()[:16]


def validate_audit_checks(audit, development, clusters):
    """Bind every published cross-check and opaque test cluster to its declared roster."""
    by_label = {label: repo for repo, labels in clusters.items() for label in labels}
    expected = {frozenset((a, b)) for a, b in combinations(by_label, 2) if by_label[a] != by_label[b]}
    checks = audit['checks']
    check(len(checks) == 1 + len(expected) and
          {frozenset(name.split('_')) for name in checks if name != 'history'} == expected,
          'incomplete cross-audit')
    for name, item in checks.items():
        counts = item['counts']
        check(item['status'] == 'PASS' and not item['blocking'] and not item['review'] and
              counts['blocked_pairs'] == counts['review_pairs'] == 0 and
              matches(HEX, item['manifest_sha256']), 'unresolved independence audit')
        if name == 'history':
            check(counts['development'] == development and counts['test'] == len(by_label) and
                  counts['test_clusters'] == counts['test_owners'] == counts['test_repositories'] == len(clusters)
                  and sorted(sorted(x) for x in item['test_clusters']) ==
                  sorted(sorted(opaque(label) for label in labels) for labels in clusters.values()),
                  'historical audit roster drift')
        else:
            check(counts['development'] == counts['test'] == counts['test_clusters'] ==
                  counts['test_owners'] == counts['test_repositories'] == 1 and
                  item['test_clusters'] == [[opaque(name.split('_')[1])]], 'cross-audit roster drift')


def validate_owners(doc, groups, inputs, name, development, kind, previous=()):
    audit = read(doc / name)
    check(audit['files'].keys() == set(groups), 'audited group scope drift')
    projects, clusters = {}, {}
    for group in groups:
        _, ticket = inputs[group]
        check(ticket['files'] == audit['files'][group], f'{group} audit file drift')
        for uid, info in ticket['projects'].items():
            repo = repository(info['repo'])
            check(uid not in projects and repo not in clusters and info['kind'] == kind,
                  'duplicate case or wrong provenance')
            if kind == 'natural':
                stratum = '0123456789abcdefghijklm' if group in ('a', 'ra') else 'nopqrstuvwxyz'
                check(repo[0] in stratum, 'incorrect owner stratum')
            projects[uid] = dict(info, group=group, lineage=repo)
            clusters[repo] = [f'new-{group}-{uid}']
    check(projects == audit['projects'], 'audit nomination drift')
    owned = audit['ownership']
    current = {owner(repo) for repo in clusters}
    prior = {owner(repo) for repo in owned['hwe_repositories'] + owned['published_repositories']}
    prior.update(owner(repo) for repo in previous)
    check(owned['status'] == 'PASS' and not owned['findings'] and len(current) == len(clusters)
          and not current & prior, 'overlapping or unresolved owners')
    validate_audit_checks(audit, development, clusters)


def validate_paired(doc, inputs):
    _, topology = inputs['topology']
    _, development = inputs['development']
    topology_audit = read(doc / 'topology-audit.json')
    expected = read(doc.parent / 'v1.11' / 'transfer-preflight.json')
    qualification = read(doc.parent / 'v1.11' / 'transfer-qualification.json')
    pairs = {}
    for tag, ticket in (('topology', topology), ('development', development)):
        projects = ticket['projects']
        check(all(p['kind'] == 'synthetic' for p in projects.values()), 'invalid paired provenance')
        _, pairs[tag] = mapping([dict(id=uid, family=repository(p['repo']), pair=repository(p['repo']),
                                      variant=p['variant']) for uid, p in projects.items()])
        check(all(ticket['checks'][named] == ticket['checks'][anonymous]
                  for _, (named, anonymous) in pairs[tag].values()), 'paired benchmark controls differ')
    topo = pairs['topology']
    check(len(topo) == 7 and topology['files'] == topology_audit['files'] and topology_audit['pairs'] ==
          {repo: dict(named=ids[0], anonymous=ids[1]) for repo, (_, ids) in topo.items()},
          'topology roster drift')
    validate_audit_checks(topology_audit, 202,
                          {repo: [f'paired-{uid}' for uid in ids] for repo, (_, ids) in topo.items()})
    check(len(pairs['development']) == 4 and development == expected and
          qualification['cases'] == development['checks'] and
          qualification['pairs'].keys() == pairs['development'].keys() and
          all(p['qualified'] is True and p['equivalent'] is True for p in qualification['pairs'].values()),
          'development roster or qualification drift')
    return pairs


def summarize(tag, groups, inputs, writer, paired):
    rows, projects = {}, {}
    for group in groups:
        cohort, ticket = inputs[group]
        rows.update(cohort)
        projects.update(ticket['projects'])
    pairs = paired if paired is not None else {
        uid: (owner(info['repo']), (uid,)) for uid, info in projects.items()
    }
    scores, flags, deltas = {}, {}, {}
    for key in KEYS:
        statuses, kinds, verified_kinds, outcomes = Counter(), Counter(), Counter(), {}
        selected = attempts = arm_errors = 0
        for uid, info in sorted(projects.items()):
            row = rows[uid]
            arm = row.get('arms', {}).get(key, {})
            patch = arm.get('selected')
            verified = bool(patch) and all(r['passed'] for r in row['extra'][patch].values())
            outcomes[uid] = verified
            taken = len(arm.get('attempts', []))
            kind = arm.get('kinds', {}).get(patch, '')
            state = arm.get('status', arm.get('error', row.get('error')))
            statuses[state] += 1
            kinds.update(arm.get('kinds', {}).values())
            if verified:
                verified_kinds[kind] += 1
            selected += bool(patch)
            attempts += taken
            arm_errors += 'error' in arm
            writer.writerow([tag, info['repo'], uid, info.get('variant', ''), key, taken,
                             arm.get('passing', 0), state, kind, arm.get('proof', {}).get('status', ''),
                             int(verified), patch or ''])
        flags[key] = {case: all(outcomes[uid] for uid in ids) for case, (_, ids) in pairs.items()}
        scores[key] = dict(passed=sum(flags[key].values()), selected=selected, attempts=attempts,
                           status=dict(statuses), arm_errors=arm_errors,
                           verified_representations=sum(outcomes.values()),
                           rejected_on_extra=selected - sum(outcomes.values()),
                           attempts_by_kind=dict(kinds), verified_by_kind=dict(verified_kinds))
        if paired is not None:
            variants = [(outcomes[named], outcomes[anonymous]) for _, (named, anonymous) in pairs.values()]
            scores[key]['naming'] = dict(named=sum(a for a, _ in variants),
                                         anonymous=sum(b for _, b in variants),
                                         discordant=sum(a != b for a, b in variants))
    for cap in CAPS:
        for a, b in ('DA', 'BA', 'CA', 'DB', 'DC'):
            deltas[f'{a}{b}{cap}'] = compare(pairs, flags[f'{a}{cap}'], flags[f'{b}{cap}'])
    channel_names = REPLICATION_ARMS['D'] if tag == 'replication' else ORIGINAL_ARMS['D']
    result = dict(n=len(pairs), representations=len(rows), arms=scores, deltas=deltas,
                  proposals={channel: sum(row.get('channels', {}).get(channel, 0) for row in rows.values())
                             for channel in channel_names},
                  channel_errors={channel: sum(channel in row.get('errors', {}) for row in rows.values())
                                  for channel in channel_names},
                  recorded_public_simulations=sum(row.get('simulations', 0) for row in rows.values()),
                  blocked=sum(row.get('error') == 'PREFLIGHT_BLOCKED' for row in rows.values()),
                  worker_errors=sum('error' in row and row['error'] != 'PREFLIGHT_BLOCKED' for row in rows.values()))
    if tag in ('natural', 'replication'):
        primary = deltas['DA192']
        gain = (primary['family_sign']['wins'] >= 2 and primary['losses'] == 0 and
                primary['min_leave_one_family_out_pp'] is not None and
                primary['min_leave_one_family_out_pp'] > 0)
        result.update(distributed_gain=gain,
                      stronger_evidence=gain and primary['family_sign']['exact_two_sided_p'] < .05)
    return result


def recount(doc=DOC):
    validate_solver(doc)
    cohorts = {'natural': ('a', 'b'), 'injected': ('challenge',),
               'topology': ('topology',), 'development': ('development',)}
    replication = [(doc / f'{g}-ledger.json').is_file() for g in ('ra', 'rb')]
    check(all(replication), 'incomplete replication ledgers')
    cohorts['replication'] = ('ra', 'rb')
    validate_solver(doc, replication=True)

    inputs, seen = {}, set()
    for groups in cohorts.values():
        for group in groups:
            data = load_group(doc, group)
            check(not seen & data[0].keys(), 'case repeated across cohorts')
            seen.update(data[0])
            inputs[group] = data
    for group in ('a', 'b', 'ra', 'rb'):
        if group in inputs:
            validate_blobs(read(doc / f'{group}-blobs.json'), inputs[group][1])
    validate_owners(doc, cohorts['natural'], inputs, 'audit.json', 188, 'natural')
    natural = [p['repo'] for group in cohorts['natural'] for p in inputs[group][1]['projects'].values()]
    validate_owners(doc, cohorts['injected'], inputs, 'challenge-audit.json', 198, 'injected', natural)
    paired = validate_paired(doc, inputs)
    previous = [p['repo'] for group in inputs if group not in cohorts['replication']
                for p in inputs[group][1]['projects'].values()]
    validate_owners(doc, cohorts['replication'], inputs, 'replication-audit.json', 216, 'natural', previous)

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator='\n')
    writer.writerow(['cohort', 'project', 'id', 'variant', 'arm', 'attempts', 'public_passes',
                     'status', 'kind', 'proof', 'verified', 'selected'])
    report = {tag: summarize(tag, groups, inputs, writer, paired.get(tag)) for tag, groups in cohorts.items()}
    return json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + '\n', buf.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='regenerate the published summary and CSV')
    args = parser.parse_args()
    try:
        report, cases = recount()
        for name, content in (('summary.json', report), ('cases.csv', cases)):
            path = DOC / name
            if args.write:
                path.write_bytes(content.encode())
            else:
                check(path.read_bytes() == content.encode(), f'{name} snapshot drift')
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f'Verification failed: {exc}\n')
    print('PASS: V1.12 sealed evidence, cohort outcomes, and snapshots')


if __name__ == '__main__':
    main()
