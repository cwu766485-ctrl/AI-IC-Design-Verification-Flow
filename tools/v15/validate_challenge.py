"""Offline, paired simulation and exact delivery checks on the frozen synthetic set.

Run from the repository root with Icarus and bubblewrap:
python -B -m tools.v15.validate_challenge --out challenge.json
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from tools.v14r5.packet import measure, packet, sources
from tools.v14r6 import observe as ob
from tools.v15 import challenge, focus, windows
from tools.v15.evaluate import changed, checked, references, require

GENERATOR = 'a3fdf2680aca02fe9f0956c89acbd1a2869116718dcbadc16a1df75965c43295'
SEEDS = (0x15A77, 0x15B88)
ARMS = {'r6': ob.render, 'v15': focus.render}


def digest(values):
    return sha256(json.dumps(values, separators=(',', ':')).encode()).hexdigest()


def collect(folder, spec, row):
    """No fixed files, mutation targets, pairing labels or generator metadata supplied."""
    row['stage'] = 'raw'
    case = json.loads((folder/'case.json').read_text())
    files = {n: (folder/n).read_text().splitlines() for n in sources(case)}
    seal = packet(folder)
    observed, width = measure(folder)
    expected = case['expected']
    bad = [i for i, (a, e) in enumerate(zip(observed, expected, strict=True)) if a != e]
    row.update(checkpoints=len(expected), failures=len(bad), observed_sha=digest(observed),
               expected_sha=digest(expected), width=width)
    row['stage'] = 'instrumented'
    trace = ob.record(folder)
    row['observations_match'] = (observed == trace['values'] and width == trace['width']
                                 and seal == trace['inputs'])
    require(row['observations_match'], 'instrumentation drift')
    require(bad, 'mutation not activated')
    first = bad[0]
    mask = observed[first] ^ expected[first]
    row['first_mismatch'] = first
    row['stage'] = 'window'
    raw = ob.table(case, trace)
    start = max(0, first - 8)
    indices = list(range(start, min(len(expected), start + 32)))
    lines = raw.splitlines(keepends=True)
    plain = lines[0] + ''.join(lines[i+1] for i in indices)
    selected = windows.select(raw, indices)
    packed = windows.pack(selected)
    restored = windows.unpack(packed)
    identical = plain == ''.join('\t'.join(r)+'\n' for r in restored) and restored == selected
    row['window'] = dict(start=start, rows=len(indices), columns=len(selected[0]),
                         tsv_bytes=len(plain.encode()), packed_bytes=len(packed.encode()),
                         tsv_over=len(plain.encode()) > ob.PAGE_BYTES,
                         packed_over=len(packed.encode()) > ob.PAGE_BYTES, exact=identical)
    if not row['window']['packed_over']:
        require(packed == windows.window(raw, indices), 'query mismatch')
    frozen = json.dumps(trace, separators=(',', ':'), allow_nan=False)
    delivered = {}
    for arm, fn in ARMS.items():
        row['stage'] = arm
        text, info = fn(folder, json.loads(frozen), spec)
        require(seal == packet(folder), 'input drift')
        valid, errors = references(text, info, files)
        delivered[arm] = valid
        row[arm] = dict(bytes=len(text.encode()), mode=info['mode'], verified_lines=len(valid),
                        brief_sha=sha256(text.encode()).hexdigest(), citation_errors=errors,
                        first_correct=f'First mismatch #{first}, XOR {mask:x},' in text)
        require(row[arm]['bytes'] == info['bytes'] <= ob.MAX_BRIEF, 'byte accounting')
    row['stage'] = 'rendered'
    return delivered


def score(root, row, delivered):
    """Open reference and label only once both renderers have finished all packets."""
    fixed, buggy = root/'fixed', root/'buggy'
    row['stage'] = 'reference'
    values, width = measure(fixed)
    case = json.loads((fixed/'case.json').read_text())
    row['reference_failures'] = sum(x != y for x, y in zip(values, case['expected'], strict=True))
    require((fixed/'case.json').read_bytes() == (buggy/'case.json').read_bytes()
            and (fixed/'bench.sv').read_bytes() == (buggy/'bench.sv').read_bytes()
            and width == row['width'], 'reference interface mismatch')
    row['stage'] = 'truth'
    truth, extra = changed(buggy, ((name, (fixed/name).read_bytes()) for name in sources(case)))
    require(truth == {(row['file'], row['line'])} and not any(extra.values()), 'wrong mutation')
    for arm in ARMS:
        row[arm]['hits'] = len(delivered[arm] & truth)
    row['stage'] = 'complete'


def exception_record(exc):
    # Do not include stderr, source text, command lines or local filesystem paths.
    result = dict(type=type(exc).__name__)
    if hasattr(exc, 'returncode'):
        result['exit'] = exc.returncode
    if isinstance(exc, ValueError) and str(exc) in {
            'instrumentation drift', 'mutation not activated', 'query mismatch',
            'input drift', 'byte accounting', 'reference interface mismatch', 'wrong mutation'}:
        result['reason'] = str(exc)
    return result


def evaluate(seed, root):
    labels = challenge.generate(root, seed)
    predictions = {}
    # Use opaque identifiers only. The locator receives an isolated copy of each
    # buggy directory and a string containing the corresponding public contract.
    for directory in sorted(p for p in root.iterdir() if p.is_dir()):
        row, delivered = {}, {}
        try:
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)/'packet'
                shutil.copytree(directory/'buggy', folder)
                delivered = collect(folder, (directory/'spec.md').read_text(), row)
        except Exception as exc:
            row['error'] = exception_record(exc)
        predictions[directory.name] = row, delivered
    require(len(labels) == len(predictions) == 48, 'invalid denominator')
    results = []
    for label in labels:
        row, delivered = predictions[label['id']]
        row.update(label)
        if 'error' not in row:
            try:
                score(root/row['id'], row, delivered)
            except Exception as exc:
                row['error'] = exception_record(exc)
        del row['file'], row['line']
        results.append(row)
    return results


def summarize(rows):
    complete = [r for r in rows if r['stage'] == 'complete']
    result = dict(samples=len(rows), complete=len(complete), errors=len(rows)-len(complete),
                  reference_clean=sum(r.get('reference_failures') == 0 for r in rows),
                  activated=sum(r.get('failures', 0) > 0 for r in rows),
                  aligned=sum(r.get('observations_match', False) for r in rows),
                  smaller=sum(r['v15']['bytes'] < r['r6']['bytes'] for r in complete),
                  larger=sum(r['v15']['bytes'] > r['r6']['bytes'] for r in complete),
                  lost=sum(r['v15']['hits'] < r['r6']['hits'] for r in complete),
                  gained=sum(r['v15']['hits'] > r['r6']['hits'] for r in complete))
    for arm in ARMS:
        result[arm] = {k: sum(r[arm][k] for r in complete)
                       for k in ('bytes', 'hits', 'verified_lines', 'citation_errors', 'first_correct')}
        result[arm]['modes'] = dict(Counter(r[arm]['mode'] for r in complete))
        result[arm]['coverage'] = result[arm]['hits']/len(rows)
    if complete:
        result['byte_reduction'] = 1 - result['v15']['bytes']/result['r6']['bytes']
    pages = [r['window'] for r in rows if 'window' in r]
    result['window'] = {k: sum(p[k] for p in pages)
                        for k in ('tsv_bytes', 'packed_bytes', 'exact', 'tsv_over', 'packed_over')}
    result['window']['smaller'] = sum(p['packed_bytes'] < p['tsv_bytes'] for p in pages)
    if pages:
        result['window']['byte_reduction'] = 1 - result['window']['packed_bytes']/result['window']['tsv_bytes']
    return result


def summary(rows):
    paired = {}
    for row in rows:
        paired.setdefault(row['fault'], {})[row['anonymous']] = row
    require(len(paired) == 24 and all(set(pair) == {False, True} for pair in paired.values()),
            'pairing changed')
    pairs = [(p[False], p[True]) for p in paired.values()
             if all(r['stage'] == 'complete' for r in p.values())]
    by_name = {label: summarize([r for r in rows if r['anonymous'] == flag])
               for label, flag in [('named', False), ('anonymous', True)]}
    differences = dict(complete_pairs=len(pairs), different_outputs=sum(
        any(x[k] != y[k] for k in ('observed_sha', 'expected_sha', 'width')) for x, y in pairs))
    for arm in ARMS:
        differences[arm] = dict(
            hit_disagreements=sum(x[arm]['hits'] != y[arm]['hits'] for x, y in pairs),
            mode_disagreements=sum(x[arm]['mode'] != y[arm]['mode'] for x, y in pairs),
            coverage_gap_pp=100*abs(by_name['named'][arm]['coverage']-by_name['anonymous'][arm]['coverage']))
    return dict(total=summarize(rows), by_name=by_name, parity=differences,
                by_family={family: summarize([r for r in rows if r['family'] == family])
                           for family in sorted({r['family'] for r in rows})}, rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    require(not args.out.exists(), 'existing report')
    checked(Path(challenge.__file__), GENERATOR)
    report = dict(scope='Offline synthetic, 24 mutations in eight families with shared infrastructure. '
                        'Renames and second stimuli are paired repeats. No model, timing or token estimates.',
                  generator_sha256=GENERATOR, window_limit=ob.PAGE_BYTES, seeds={})
    for seed in SEEDS:
        with TemporaryDirectory() as temp:
            batch = summary(evaluate(seed, Path(temp)/'fixtures'))
            report['seeds'][hex(seed)] = batch
            print(hex(seed), json.dumps(batch['total'], sort_keys=True), flush=True)
    with args.out.open('x') as f:
        json.dump(report, f, indent=2, sort_keys=True, allow_nan=False)
        f.write('\n')


if __name__ == '__main__':
    main()
