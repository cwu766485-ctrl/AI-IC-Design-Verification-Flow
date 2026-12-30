"""Evaluator-only replay for pinned, trusted fixtures after both prediction orders seal."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import shutil

from runtime.evidence.evidence_store import EvidenceStore
from tools.v12.transfer.simulate import run_sv
from tools.v14r3.agent import ROOT, digest, encoded, execute, read, require, save
from tools.v14r3.edits import apply
from tools.v14r3.engine import parse
from tools.v14r3.study import validate


def check_seal(trial):
    seal = read(trial / 'predictions.json')
    require(validate(trial) == seal, 'unsealed or changed predictions')
    return seal


def replay(rtl, bench, expected, folder):
    run = run_sv(rtl, bench, folder)
    if not run['ok']:
        return dict(error=run['error'])
    try:
        values, width = parse(run['stdout'], len(expected))
    except ValueError:
        return dict(error='invalid output')
    return dict(misses=sum(x != y for x, y in zip(values, expected, strict=True)),
                width=width, count=len(values), observations=sha256(run['stdout'].encode()).hexdigest())


def confirm(trial, key, label, out):
    public = trial / 'public' / key
    pred = read(trial / 'forward' / key / 'result.json')
    report = pred['report']
    rtl = (public / 'unit.sv').read_bytes().decode()
    bench = (public / 'bench.sv').read_text()
    expected = read(public / 'case.json')['expected']

    def check(text, name):
        return dict(public=replay(text, bench, expected, out / name / 'public'),
                    extra=replay(text, label['hidden_bench'], label['hidden_expected'],
                                 out / name / 'extra'))

    original = check(rtl, 'original')
    reference = check(label['clean'], 'reference')
    require(all(part.get('misses') == 0 for part in reference.values()), 'invalid clean contract')
    if 'observation_sha256' in report:
        require(original['public'].get('observations') == report['observation_sha256'] and
                original['public']['misses'] == report['failed'], 'original replay drift')
    # Positive control only. The known solution never enters probe or observe.
    review = out / 'positive'
    shutil.copytree(public, review)
    (review / 'candidate.sv').write_bytes(label['clean'].encode())
    positive = execute(review, out / 'review', 'review')['report']
    require(positive['attempts'] <= 2, 'review overspend')

    possible = {}
    for row in pred['probes']:
        text = apply(rtl, row['edit'])
        sha = sha256(text.encode()).hexdigest()
        require(row['sha256'] == sha, 'counterfactual drift')
        if ('error' in row or row['regressed'] or row['recovered'] != report['failed']
                or sha in possible):
            continue
        result = check(text, sha)
        require(result['public'].get('misses') == 0 and
                result['public']['observations'] == row['observations'], 'public replay drift')
        possible[sha] = result
    require(len(possible) == report.get('plausible', 0), 'plausible count mismatch')
    if report['status'] == 'HYPOTHESIS':
        e = report['evidence']
        line = e['edit']['line']
        store = EvidenceStore(public)
        ident = store.add_span('unit.sv', line, line)
        require(ident == e['id'] and store.resolve(ident) == e['source'], 'invalid citation')
        require(list(possible) == [e['trial_sha256']] and
                any(r['sha256'] == e['trial_sha256'] and r['edit'] == e['edit']
                    for r in pred['probes']), 'unsupported advice')
    save(out / 'validation.json', dict(original=original, reference=reference,
                                      possible=possible, positive=positive))


def receipt(trial, out):
    predictions = check_seal(trial)
    labels = read(trial / 'labels.json')
    require({p.name for p in out.iterdir() if p.is_dir()} == set(labels), 'replay scope drift')
    files = {k: [digest(out / k / name) for name in ('validation.json', 'review/receipt.json',
             'review/result.json', 'review/summary.json')] for k in labels}
    return dict(predictions=predictions, validation=sha256(encoded(files)).hexdigest(),
                replay_code=digest(Path(__file__)), simulator=digest(ROOT/'tools/v12/transfer/simulate.py'))


def run(trial, out, jobs):
    check_seal(trial)
    labels = read(trial / 'labels.json')
    out.mkdir(mode=0o700, parents=True)

    def one(k):
        confirm(trial, k, labels[k], out / k)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for n, _ in enumerate(pool.map(one, sorted(labels)), 1):
            if n % 20 == 0 or n == len(labels):
                print('validated', n, flush=True)
    save(out / 'receipt.json', receipt(trial, out))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--jobs', type=int, default=4, choices=range(1, 9))
    args = parser.parse_args()
    run(args.trial.resolve(), args.out.resolve(), args.jobs)
