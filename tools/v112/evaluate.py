"""Seal public-only hypothesis selection before opening additional simulation suites."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet, sources
from tools.v17.evaluate import test_extra
from tools.v17.repair import choose
from tools.v19.source import identity
from tools.v110.cohorts import hashes
from tools.v110.compat import profile
from tools.v110.evaluate import isolated
from tools.v110.replica.evaluate import preflight
from tools.v112.freeze import DOC, WORKER, install
from tools.v111.search import admit

CAPS = (24, 192)
FIXTURES = ('private','stress')


REPLICATION = ('ra','rb')


def version(key):
    if key in REPLICATION:
        return 'solver-r2.json','replication-protocol.json',WORKER.replace('v112.worker','v112.replica')
    return 'solver.json','protocol.json',WORKER


def pins(key):
    manifest,protocol,worker = version(key)
    return dict(solver=digest(DOC/manifest), protocol=digest(DOC/protocol),
                launcher=sha256(worker.encode()).hexdigest(),
                preflight=digest(DOC/(key+'-preflight.json')))


def receipt_output(path, value, replay):
    if replay:
        require(path.read_bytes() == encoded(value), f'replay differs from {path.name}')
    else:
        save(path, value)


def select(root, out, key, ticket, jobs, *, replay=False):
    out.mkdir(mode=0o700)
    with TemporaryDirectory() as tmp:
        code = Path(tmp)
        manifest,_,worker = version(key)
        install(code,source=manifest)
        def process(uid):
            mode = ticket['checks'][uid]['profile']
            if mode == 'blocked':
                result = dict(error='PREFLIGHT_BLOCKED')
            else:
                try:
                    result = isolated(root/uid/'public', code, mode, worker)
                except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
                    print(uid, type(exc).__name__, str(exc)[-600:], flush=True)
                    result = dict(error=type(exc).__name__)
            path = out/(uid+'.json')
            save(path, result)
            path.chmod(0o400)
            print(uid, 'recorded', flush=True)
            return uid, digest(path)
        with ThreadPoolExecutor(max_workers=jobs) as executor:
            decisions = dict(executor.map(process, ticket['checks']))
    require(hashes(root) == ticket['files'], 'fixture drift')
    seal = dict(**pins(key), decisions=decisions)
    save(out/'seal.json', seal)
    receipt_output(DOC/(key+'-seal.json'), seal, replay)


def verify_row(root, row, precheck):
    if 'error' in row:
        return dict(error=row['error'])
    public = root/'public'
    require(row['inputs'] == packet(public) and row['profile'] == precheck['profile'], 'input drift')
    spec = read(public/'case.json')
    for suite in FIXTURES:
        case = read(root/suite/'case.json')
        require(sources(spec) == sources(case) and spec['top'] == case['top'], 'design drift')
    require(len({digest(root/s/'bench.sv') for s in ('public', *FIXTURES)}) == 3, 'same fixture')
    trials, decisions = row['results'], row['decisions']
    require(set(decisions) == {arm+str(n) for arm in 'ABCD' for n in CAPS}, 'missing decisions')
    journal, arms, extra = {}, {}, {}
    for h, t in trials.items():
        edits = t['edits']
        require(sha256(encoded(edits)).hexdigest() == h and 1 <= len(edits) <= 8 and
                len({(e['file'],e['line']) for e in edits}) == len(edits), 'edit binding')
        journal[h] = dict(lines=len(edits), files=len({e['file'] for e in edits}), status=t['status'],
                          simulations=t['simulations'], tree=t.get('tree'), errors=t.get('wrong_bits'))
        if t['status'] == 'PASS':
            require(t['wrong_bits'] == 0 and t['outcomes'] == sha256(encoded(spec['expected'])).hexdigest(),
                    'inconsistent public pass')
    require(set(row['strict']) == set(decisions), 'missing strict replay')
    for key, selection in decisions.items():
        side = row['strict'][key]
        if 'error' in side:
            require(side == selection, 'partial failure')
            arms[key] = side
            continue
        seq = side['attempts']
        require(len(seq) == len({identity(trials[h]['edits']) for h in seq}) <= int(key[1:])
                and all(side[k] == v for k,v in choose(seq, trials).items()), 'strict replay')
        require(admit(public, side, trials) == selection, 'certification drift')
        h = selection['selected']
        if h and h not in extra:
            extra[h] = test_extra(root, trials[h], FIXTURES)
        arms[key] = selection
    return dict(arms=arms, trials=journal, extra=extra, profile=row['profile'],
                accounting=row['accounting'], channels={k:len(v) for k,v in row['channels'].items()},
                errors=row['errors'], simulations=row['simulations'])


def verify(root, out, key, ticket, jobs, *, replay=False):
    path = DOC/(key+'-seal.json')
    seal = read(path)
    require(digest(out/'seal.json') == digest(path) and seal == dict(**pins(key), decisions=seal['decisions'])
            and seal['decisions'].keys() == ticket['checks'].keys(), 'unbound decisions')
    for uid, expected in seal['decisions'].items():
        require(digest(out/(uid+'.json')) == expected, 'decision drift')
    def process(uid):
        row = read(out/(uid+'.json'))
        with profile(ticket['checks'][uid]['profile'] if 'error' not in row else 'strict'):
            return uid, verify_row(root/uid, row, ticket['checks'][uid])
    with ThreadPoolExecutor(max_workers=jobs) as executor:
        rows = dict(executor.map(process, ticket['checks']))
    require(hashes(root) == ticket['files'], 'verification drift')
    receipt_output(DOC/(key+'-ledger.json'), dict(rows=rows, seal=digest(path)), replay)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['preflight','select','verify'])
    parser.add_argument('key', choices=['a','b','challenge','development','topology',*REPLICATION])
    parser.add_argument('root', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--jobs', type=int, default=3)
    parser.add_argument('--replay', action='store_true',
                        help='compare with immutable published receipts, never write them')
    args = parser.parse_args()
    key, root = args.key, args.root
    receipt = DOC/(key+'-preflight.json')
    if args.action == 'preflight':
        if not args.replay:
            return preflight(root, receipt)
        with TemporaryDirectory() as tmp:
            actual = Path(tmp) / receipt.name
            preflight(root, actual)
            return receipt_output(receipt, read(actual), True)
    ticket = read(receipt)
    require(ticket['files'] == hashes(root), 'packet changes')
    if key == 'topology':
        report = read(DOC/'topology-audit.json')
        require(ticket['files'] == report['files'] and all(c['status']=='PASS' for c in report['checks'].values()), 'topology drift')
    if key in ('a','b','challenge',*REPLICATION):
        report = 'replication-audit.json' if key in REPLICATION else 'challenge-audit.json' if key == 'challenge' else 'audit.json'
        audit = read(DOC/report)
        require(ticket['files'] == audit['files'][key] and audit['ownership']['status'] == 'PASS'
                and all(c['status'] == 'PASS' for c in audit['checks'].values()), 'lineage check')
    (select if args.action == 'select' else verify)(root, args.out, key, ticket, args.jobs, replay=args.replay)


if __name__ == '__main__':
    main()
