"""Read-only R5/R6 compatibility audit. No simulators, models or new answer selection."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.v14r5.packet import packet
from tools.v15.evaluate import DOCS, SEALS, require
from tools.v15.trial_check import data, read
from tools.v161.history import INDICES
from tools.v161.repair import apply_answer, verified

# Retrospective pins of the six ordered pair receipts per batch, not preregistration.
PAIR_PINS = {
    'r5': '947fe037f37cfe42c84615b311ac5f91fb0c3a12094ffb465498fc8e1b2effc4',
    'r6': '62bb9921a820b8492ab956742077cb9e17152d2d8dac264c169352ba66d82d48',
}
INVALID = (OSError, ValueError, KeyError, TypeError)


def batch_inputs(batch, root):
    doc = DOCS / batch
    seal = read(doc / 'seal.json', SEALS[batch])
    plan = read(doc / 'plan.json', seal['plan.json'])
    require(not root.is_symlink() and not (root / 'trial').is_symlink(), 'archive link')
    pairs = [data(root / 'trial' / f'pair-{i}.json') for i in INDICES]
    pin = sha256(''.join(sha256(raw).hexdigest() for raw in pairs).encode()).hexdigest()
    require(pin == PAIR_PINS[batch], 'pair receipt drift')
    return seal, plan, dict(zip(INDICES, map(json.loads, pairs), strict=True))


def check_answer(root, row, rec, pre, inputs):
    i, arm = row['index'], row['arm']
    row['reason'] = 'RECEIPT_MISMATCH'
    require(rec['project'] == i and rec['arm'] == arm and rec['seal'] == SEALS[row['batch']]
            and rec['eligible'] is True and type(rec['tests_pass']) is bool, 'scope')
    row['old_pass'] = rec['tests_pass']
    row['reason'] = 'UNBOUND_ORIGINAL'
    require(rec['bound'] is True, 'unbound original')
    row['reason'] = 'PUBLIC_DRIFT'
    src = root / i / 'public'
    files = {k[7:]: h for k, h in inputs.items() if k.startswith('public/')}
    require(not src.parent.is_symlink() and packet(src) == files
            and all(rec['public_inputs'].get(k) == h for k, h in files.items()), 'public drift')
    row['reason'] = 'MISSING_OR_INVALID_ANSWER'
    path = root / 'trial' / (i + arm) / 'private'
    require(not path.parent.is_symlink() and not path.is_symlink(), 'answer link')
    answer = read(path / 'answer.json')
    row['reason'] = 'REBIND_FAILED'
    with TemporaryDirectory() as tmp:
        dest = Path(tmp)
        for name in files:
            (dest / name).write_bytes(data(src / name))
        require(packet(dest) == files, 'copy drift')
        tree = apply_answer(dest, answer)
    row['reason'] = 'CANDIDATE_MISMATCH'
    require(tree == rec['candidate'], 'candidate drift')
    row['same_candidate'] = True
    row['reason'] = 'INVALID_EVIDENCE'
    passed = verified(rec, pre)
    row.update(status='PASS' if passed else 'FAIL',
               public_width=pre['checks']['public_fixed']['width'],
               extra_width=pre['checks']['private_fixed']['width'])
    del row['reason']


def audit(r5, r6):
    rows = []
    for batch, root in [('r5', r5), ('r6', r6)]:
        try:
            seal, plan, pairs = batch_inputs(batch, root)
        except INVALID:
            pairs = None
        for i in INDICES:
            for arm in 'AD':
                row = dict(batch=batch, index=i, arm=arm, status='BLOCKED', reason='INVALID_BATCH')
                rows.append(row)
                if pairs is None:
                    continue
                try:
                    row['reason'] = 'INVALID_PREFLIGHT'
                    name = f'preflight-{i}.json'
                    pre = read(DOCS / batch / name, seal[name])
                    require(set(pairs[i]) == set('AD'), 'arm scope')
                    check_answer(root, row, pairs[i][arm], pre, plan['inputs'][i])
                except INVALID:
                    # Publish only a controlled reason. Never export source, paths or answers.
                    continue
    return dict(scope='R5_R6_COMPATIBILITY_ONLY', sessions=0, simulations=0,
                submissions=len(rows), same_candidate=sum(r.get('same_candidate', False) for r in rows),
                old_pass=sum(r.get('old_pass', False) for r in rows),
                passed=sum(r['status'] == 'PASS' for r in rows),
                blocked=sum(r['status'] == 'BLOCKED' for r in rows),
                regressions=sum(r.get('old_pass') is True and r['status'] == 'FAIL' for r in rows),
                rows=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('r5', 'r6'):
        parser.add_argument('--' + key, type=Path, required=True)
    result = audit(**vars(parser.parse_args()))
    print(json.dumps(result, indent=2, sort_keys=True))
    if result['blocked'] or result['regressions']:
        raise SystemExit(1)
