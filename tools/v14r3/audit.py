"""Replay all trusted interventions with a second driver and reconstruct the six dynamic rankings."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import tempfile

from tools.v12.transfer.simulate import run_sv
from tools.v14r3.agent import digest, read, require, save
from tools.v14r3.validation import check_seal


def sample(code, bench, size):
    with tempfile.TemporaryDirectory() as tmp:
        result = run_sv(code.decode(), bench, Path(tmp))
    if not result['ok']:
        return None
    lines = result['stdout'].splitlines()
    values = []
    for i, line in enumerate(lines):
        tokens = line.split()
        if len(tokens) != 3 or tokens[:2] != ['OBS', str(i)] or set(tokens[2]) - {'0','1'}:
            return None
        values.append(tokens[2])
    if len(values) != size or len({len(v) for v in values}) != 1:
        return None
    return [int(v, 2) for v in values], len(values[0]), sha256(result['stdout'].encode()).hexdigest()


def dynamic(order, effects, fails, passes, method):
    strengths = dict.fromkeys(order, 0)
    for span, changed, good, loss in effects:
        if method == 'X':
            score = Fraction(changed**2, fails * (changed + loss)) if changed else 0
        else:
            score = Fraction(good, fails) - Fraction(loss, passes) if passes else 0
        strengths[span] = max(strengths[span], score)
    keys = {s: (-strengths[s], order[s]) for s in order}
    return {s:sum(k <= keys[s] for k in keys.values()) for s in keys}


def tails(groups):
    result = {}
    for group in groups:
        for span in group['spans']:
            key = tuple(span)
            require(key not in result, 'duplicate span')
            result[key] = group['tail']
        require(len(result) == group['tail'], 'broken tie boundary')
    return result


def audit_one(trial, key):
    data = read(trial/'forward'/key/'result.json')
    report = data['report']
    packet = trial/'public'/key
    bench = (packet/'bench.sv').read_text()
    code = (packet/'unit.sv').read_bytes()
    expected = read(packet/'case.json')['expected']
    original = sample(code, bench, len(expected))
    require(original and original[2] == report.get('observation_sha256'), 'original drift')
    before, width, _ = original
    bad = {i for i,x in enumerate(before) if x != expected[i]}
    require(len(bad) == report['failed'], 'bad failure count')
    static = tails(data['ranks'].get('S', []))
    records = []
    totals = Counter(originals=1)
    for row in data['probes']:
        edit = row['edit']
        a,b = edit['start'], edit['end']
        require(0 <= a < b <= len(code) and code[a:b].decode() == edit['before'] and
                code[:a].count(b'\n') + 1 == edit['line'] and tuple(edit['span']) in static,
                'bad edit')
        changed = code[:a] + edit['after'].encode() + code[b:]
        require(sha256(changed).hexdigest() == row['sha256'], 'digest drift')
        obs = sample(changed, bench, len(expected))
        totals['probes'] += 1
        if not obs or obs[1] != width:
            require('error' in row, 'missing failure')
            totals[row['error']] += 1
            records.append(None)
            continue
        require(row.get('observations') == obs[2], 'intervention output drift')
        different = {i for i,x in enumerate(obs[0]) if x != before[i]}
        wrong = {i for i,x in enumerate(obs[0]) if x != expected[i]}
        counts = (len(different & bad),len(bad - wrong),len(wrong - bad))
        require(counts == (row['changed'],row['recovered'],row['regressed']), 'effect drift')
        records.append((tuple(edit['span']), *counts))
        totals['valid'] += 1
    for arm, groups in data['ranks'].items():
        if arm == 'S':
            continue
        prefix = [r for r in records[:int(arm[1:])] if r]
        require(dynamic(static, prefix, len(bad), len(expected)-len(bad), arm[0]) == tails(groups),
                'dynamic rank drift')
        totals['rankings'] += 1
    return totals


def run(trial, out):
    seal = check_seal(trial)
    with ThreadPoolExecutor(max_workers=4) as pool:
        totals = sum(pool.map(lambda k:audit_one(trial,k), sorted(read(trial/'labels.json'))), Counter())
    require(seal == check_seal(trial), 'trial drift')
    save(out, dict(counts=dict(totals), predictions=seal['predictions'], auditor=digest(Path(__file__)),
                   static_order='inherited', simulator='same Icarus, separate invocation and parser'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    run(args.trial, args.out)
