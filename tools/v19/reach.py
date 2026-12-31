"""Post-selection evaluator: line coverage of attempted patches, never a repair score."""
import argparse
from difflib import SequenceMatcher
from hashlib import sha256
import json
from pathlib import Path

from tools.v14r2.isolation import digest, read
from tools.v14r2.spectrum import encoded, require

DOC = Path(__file__).resolve().parents[2]/'docs/v1.9'


def changes(original, fixed):
    """Raw line diff. Positions always refer to the parent, including comments and blanks."""
    require(original.keys() == fixed.keys(), 'file manifest drift')
    sites, ambiguous, inserted, removed = set(), 0, 0, 0
    for name, source in original.items():
        old, new = source.splitlines(), fixed[name].splitlines()
        for tag, i, j, a, b in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if tag == 'equal':
                continue
            sites.update((name, n+1) for n in range(i, j))
            if j-i != b-a:
                ambiguous += 1
                inserted += max(0, b-a-(j-i))
                removed += max(0, j-i-(b-a))
    return sites, dict(parent_lines=len(sites), unequal_hunks=ambiguous,
                       surplus_new=inserted, surplus_old=removed)


def measure(sites, ambiguous, trials, truth):
    """A union is not a single repair. Never infer full coverage of insertions."""
    union, best, exact, errors = set(), 0, 0, []
    for trial in trials:
        hit = {(e['file'], e['line']) for e in trial['edits']} & sites
        union.update(hit)
        best = max(best, len(hit))
        exact += int(trial.get('tree') == truth)
        if trial['status'] in ('PASS', 'FAIL'):
            n = trial['wrong_bits']
            require(type(n) is int and n >= 0 and (n == 0) == (trial['status'] == 'PASS'),
                    'invalid residual')
            errors.append(n)
    return dict(attempts=len(trials), measured=len(errors), min_public_wrong_bits=min(errors, default=None),
                touched_union=len(union), most_touched_together=best,
                all_locations_one_attempt=None if ambiguous or not sites else best == len(sites),
                byte_identical_trees=exact)


def audit(root, raw, group):
    """Read only frozen histories, sealed worker output and the corresponding existing verdicts."""
    expected = read(DOC/'selection.json')[group]['files']
    require({str(p.relative_to(root)):digest(p) for p in root.rglob('*') if p.is_file()} == expected,
            'sample drift')
    report = read(DOC/'offline'/(group+'.json'))
    seal = raw/'seal.json'
    require(digest(seal) == report['pin'] == read(DOC/'offline/pins.json')[group], 'seal drift')
    ids = read(seal)['decisions']
    require(set(ids) == set(read(root/'ids.json')) == set(report['rows']), 'scope drift')
    out = {}
    for uid, pin in ids.items():
        path = raw/(uid+'.json')
        require(digest(path) == pin, 'worker drift')
        worker, row = read(path), report['rows'][uid]
        if 'error' in worker:
            require(worker['error'] == row['error'], 'worker status drift')
            out[uid] = dict(error=worker['error'])
            continue
        public, fixed = root/uid/'public', root/uid/'private/rtl'
        case = read(public/'case.json')
        files = case['files'] + case.get('headers', [])
        truth = sha256(encoded({f:digest(fixed/f) for f in files})).hexdigest()
        require(truth == row['reference_tree'] and all(digest(public/f) == worker['inputs'][f]
                                                       for f in files), 'source drift')
        sites, meta = changes({f:(public/f).read_text() for f in files},
                              {f:(fixed/f).read_text() for f in files})
        arms = {}
        require(worker['decisions'].keys() == row['arms'].keys(), 'arm drift')
        for arm, choice in worker['decisions'].items():
            ref = row['arms'][arm]
            if 'error' in choice:
                require(choice['error'] == ref['error'], 'arm status drift')
                arms[arm] = dict(error=choice['error'])
                continue
            require(choice['attempts'] == [t['hash'] for t in ref['trials']], 'attempt drift')
            trials = [worker['results'][h] for h in choice['attempts']]
            for t, old in zip(trials, ref['trials'], strict=True):
                require(t.get('tree') == old['tree'] and t.get('wrong_bits') == old['errors']
                        and t['status'] == old['status'], 'result drift')
            arms[arm] = measure(sites, meta['unequal_hunks'], trials, truth)
        out[uid] = dict(diff=meta, arms=arms)
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('a', 'b', 'choices'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    rows = {k:audit(getattr(args,k), args.choices/(k+'choices'), k) for k in 'ab'}
    print(json.dumps(rows, indent=2, sort_keys=True))
