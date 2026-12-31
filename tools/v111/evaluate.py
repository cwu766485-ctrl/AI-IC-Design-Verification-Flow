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
from tools.v111.freeze import DOC, WORKER, install
from tools.v111.search import admit

CAPS = (24, 192)
FIXTURES = ('private','stress')


def source(key):
    return {'replication':'solver-r2.json', 'transfer':'solver-r3.json'}.get(key, 'solver.json')


def pins(key):
    protocol = key+'-protocol.json' if key in ('replication','transfer') else 'protocol.json'
    return dict(solver=digest(DOC/source(key)), protocol=digest(DOC/protocol),
                launcher=sha256(WORKER.encode()).hexdigest(),
                preflight=digest(DOC/(key+'-preflight.json')))


def select(root, out, key, ticket, jobs):
    out.mkdir(mode=0o700)
    with TemporaryDirectory() as tmp:
        code = Path(tmp)
        install(code, source=source(key))
        def process(uid):
            mode = ticket['checks'][uid]['profile']
            if mode == 'blocked':
                result = dict(error='PREFLIGHT_BLOCKED')
            else:
                try:
                    result = isolated(root/uid/'public', code, mode, WORKER)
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
    save(DOC/(key+'-seal.json'), seal)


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
    for raw, proven in [('A','B'), ('C','D')]:
        for n in CAPS:
            key, second = raw+str(n), proven+str(n)
            side = decisions[key]
            if 'error' in side:
                require(side == decisions[second], 'partial failure')
                arms[key] = arms[second] = side
                continue
            seq = side['attempts']
            require(len(seq) == len({identity(trials[h]['edits']) for h in seq}) <= n and
                    all(side[k] == v for k,v in choose(seq, trials).items()), 'strict replay')
            require(admit(public, side, trials) == decisions[second], 'certification drift')
            for arm in (key, second):
                d = decisions[arm]
                h = d['selected']
                if h and h not in extra:
                    extra[h] = test_extra(root, trials[h], FIXTURES)
                arms[arm] = {k:d[k] for k in ('status','passing','selected')}
                if arm == key:
                    arms[arm].update({k:d[k] for k in ('attempts','kinds','proxy_pairs','blocked')})
                if 'proof' in d:
                    arms[arm]['proof'] = d['proof']
    return dict(arms=arms, trials=journal, extra=extra, profile=row['profile'],
                accounting=row['accounting'], joint=len(row['joint']), simulations=row['simulations'])


def verify(root, out, key, ticket, jobs):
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
    save(DOC/(key+'-ledger.json'), dict(rows=rows, seal=digest(path)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['preflight','select','verify'])
    parser.add_argument('key', choices=['a','b','control','replication','transfer'])
    parser.add_argument('root', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--jobs', type=int, default=3)
    args = parser.parse_args()
    key, root = args.key, args.root
    receipt = DOC/(key+'-preflight.json')
    if args.action == 'preflight':
        return preflight(root, receipt)
    ticket = read(receipt)
    require(ticket['files'] == hashes(root), 'packet changes')
    if key in ('a','b'):
        audit = read(DOC/'audit.json')
        require(ticket['files'] == audit['files'][key] and audit['ownership']['status'] == 'PASS'
                and all(c['status'] == 'PASS' for c in audit['checks'].values()), 'lineage check')
    (select if args.action == 'select' else verify)(root, args.out, key, ticket, args.jobs)


if __name__ == '__main__':
    main()
