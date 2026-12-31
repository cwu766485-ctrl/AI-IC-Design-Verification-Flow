"""Offline comparison. Seal every group's decisions before any additional verification."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v110.cohorts import hashes
from tools.v110.compat import profile
from tools.v110.evaluate import isolated
from tools.v110.replica.evaluate import preflight
from tools.v112.evaluate import receipt_output, verify_row
from tools.v113.guard import GROUPS, controls, screening
from tools.v113.freeze import DOC, WORKER, PRIOR, install


def pins(group):
    return dict(solver=digest(DOC/'solver.json'), baseline=digest(DOC/'baseline.json'),
                protocol=digest(DOC/'protocol.json'), audit=digest(DOC/'audit.json'),
                launcher=sha256(WORKER.encode()).hexdigest(),
                preflight=digest(DOC/f'{group}-preflight.json'))


def checked(data):
    screening()
    audit = read(DOC/'audit.json')
    tickets = {g: read(DOC/f'{g}-preflight.json') for g in GROUPS}
    for group, ticket in tickets.items():
        require(hashes(data/group) == ticket['files'] == audit['files'][group], 'input drift')
    return tickets


def select(data, out, tickets, jobs, replay, previous=False):
    root = out / ('control' if previous else 'run')
    for group in GROUPS:
        (root/group).mkdir(mode=0o700, parents=True)
    with TemporaryDirectory() as tmp:
        code = Path(tmp)
        install(code, previous=previous)
        def one(item):
            group, uid = item
            mode = tickets[group]['checks'][uid]['profile']
            if mode == 'blocked':
                result = dict(error='PREFLIGHT_BLOCKED')
            else:
                try:
                    result = isolated(data/group/uid/'public', code, mode, PRIOR if previous else WORKER)
                except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
                    print(group, uid, type(exc).__name__, str(exc)[-600:], flush=True)
                    result = dict(error=type(exc).__name__)
            path = root/group/(uid+'.json')
            save(path, result)
            path.chmod(0o400)
            print(group, uid, 'recorded', flush=True)
            return uid, digest(path)
        items = [(g, uid) for g in GROUPS for uid in tickets[g]['checks']]
        require(len(items) == len({uid for _, uid in items}), 'duplicate sample')
        with ThreadPoolExecutor(jobs) as pool:
            digests = dict(pool.map(one, items))
    for g in GROUPS:
        require(hashes(data/g) == tickets[g]['files'], 'fixture drift')
        seal = dict(**pins(g), decisions={i: digests[i] for i in tickets[g]['checks']})
        if previous:
            seal.update(launcher=sha256(PRIOR.encode()).hexdigest(), solver=seal['baseline'])
        save(root/g/'seal.json', seal)
        receipt_output(DOC/f"{g}-{'control' if previous else 'seal'}.json", seal, replay)


def bound(out, tickets, previous=False):
    raw = out/('control' if previous else 'run')
    for g in GROUPS:
        path = DOC/f"{g}-{'control' if previous else 'seal'}.json"
        seal = read(path)
        expected = pins(g)
        if previous:
            expected.update(launcher=sha256(PRIOR.encode()).hexdigest(), solver=expected['baseline'])
        require(seal == dict(**expected, decisions=seal['decisions']) and
                digest(path) == digest(raw/g/'seal.json') and
                seal['decisions'].keys() == tickets[g]['checks'].keys(), 'seal mismatch')
        for uid, value in seal['decisions'].items():
            require(digest(raw/g/(uid+'.json')) == value, 'decision drift')
    return raw


def parity(out, tickets, replay):
    current = bound(out, tickets)
    prior = bound(out, tickets, previous=True)
    for g in GROUPS:
        rows = {}
        for uid in tickets[g]['checks']:
            a, b = [read(root/g/(uid+'.json')) for root in (current, prior)]
            if 'error' in a or 'error' in b:
                rows[uid] = dict(status=('BLOCKED' if a.get('error') == 'PREFLIGHT_BLOCKED'
                                         else 'BOTH_ERROR') if a == b else 'DIFFERENT')
                continue
            match = all(a[key]['A'+cap] == b[key]['D'+cap]
                        for key in ('decisions','strict') for cap in ('24','192'))
            trials = b['decisions']['D192'].get('attempts', [])
            same = all(a['results'].get(k) == b['results'][k] for k in trials)
            rows[uid] = dict(status='MATCH' if match and same else 'DIFFERENT',
                             attempts=len(trials), decisions=match, trials=same)
        receipt_output(DOC/f'{g}-parity.json', dict(rows=rows, seal=digest(DOC/f'{g}-seal.json'),
                       control=digest(DOC/f'{g}-control.json')), replay)
        print(g, [v['status'] for v in rows.values()], flush=True)


def verify(data, out, tickets, jobs, replay):
    parity(out, tickets, replay=True)
    controls()
    raw = bound(out, tickets)
    for group, ticket in tickets.items():
        def one(uid):
            result = read(raw/group/(uid+'.json'))
            control = ticket['checks'][uid]
            with profile(control['profile'] if 'error' not in result else 'strict'):
                return uid, verify_row(data/group/uid, result, control)
        with ThreadPoolExecutor(jobs) as pool:
            rows = dict(pool.map(one, ticket['checks']))
        require(hashes(data/group) == ticket['files'], 'fixture drift')
        receipt_output(DOC/f'{group}-ledger.json', dict(rows=rows, seal=digest(DOC/f'{group}-seal.json')), replay)
        print(group, 'verified', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('preflight', 'select', 'control', 'verify', 'parity'))
    p.add_argument('data', type=Path)
    p.add_argument('out', type=Path)
    p.add_argument('--jobs', type=int, default=4)
    p.add_argument('--replay', action='store_true')
    args = p.parse_args()
    if args.action == 'preflight':
        for group in GROUPS:
            with TemporaryDirectory() as tmp:
                path = Path(tmp)/'ticket.json'
                preflight(args.data/group, path)
                receipt_output(DOC/f'{group}-preflight.json', read(path), args.replay)
        return
    tickets = checked(args.data)
    if args.action == 'parity':
        return parity(args.out, tickets, args.replay)
    kwargs = dict(data=args.data, out=args.out, tickets=tickets, jobs=args.jobs, replay=args.replay)
    if args.action == 'verify':
        return verify(**kwargs)
    select(**kwargs, previous=args.action == 'control')


if __name__ == '__main__':
    main()
