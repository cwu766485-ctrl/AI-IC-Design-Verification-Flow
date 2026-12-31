"""Re-materialize the twelve published R5/R6 *development* fixtures offline.

Only the original public RTL, bench and expected values reach the public copy.
Do not walk the archives, run project scripts or open a reference implementation.
"""
import argparse
import json
from pathlib import Path

from tools.v15.evaluate import DOCS, R5_PROJECTS, SEALS, checked, require

INDICES = tuple(str(n) for n in range(1, 7))
TEST = ('case.json', 'bench.sv')


def frozen(batch, archive):
    doc = DOCS / batch
    seal = json.loads(checked(doc / 'seal.json', SEALS[batch]))
    plan = json.loads(checked(doc / 'plan.json', seal['plan.json']))
    projects = json.loads(checked(doc / 'projects.json', plan.get('projects', R5_PROJECTS)))
    require(set(projects) == set(plan['inputs']) == set(INDICES), 'incomplete historical batch')
    require(not archive.is_symlink(), 'archive link')
    for index in INDICES:
        key = f'{batch}-{index}'
        report = f'preflight-{index}.json'
        checks = json.loads(checked(doc / report, seal[report]))['checks']
        root = archive / index
        require(not root.is_symlink(), 'case link')
        inputs = plan['inputs'][index]
        files = {}
        for side in ('public', 'private'):
            original = checks[side + '_original']
            fixed = checks[side + '_fixed']
            require(original['checked'] == fixed['checked'] and original['failures'] > 0
                    and fixed['failures'] == 0, key + ' historical control failed')
            require(not (root / side).is_symlink(), 'test folder link')
            names = set(TEST)
            if side == 'public':
                names.update(projects[index]['paths'])
                require({k for k in inputs if k.startswith('public/')}
                        == {'public/' + n for n in names}, 'public file list drift')
            for name in sorted(names):
                rel = side + '/' + name
                require(Path(name).name == name and not (root / rel).is_symlink(), 'file link or path')
                files[rel] = checked(root / rel, inputs[rel])
        require(files['public/bench.sv'] != files['private/bench.sv'], 'duplicate test')
        yield key, files


def export(r5, r6, out, public):
    targets = (out.resolve(), public.resolve())
    for a, b in (targets, targets[::-1]):
        require(not a.exists() and not a.is_relative_to(b), 'use two fresh, separate outputs')
        require(all(not a.is_relative_to(src.resolve()) for src in (r5, r6)), 'archive is read-only')
    # Check both full batches before publishing either index. Never drop a failed case.
    cases = dict([*frozen('r5', r5), *frozen('r6', r6)])
    for dest in (out, public):
        dest.mkdir(mode=0o700, parents=True)
        for key, files in cases.items():
            for name, data in files.items():
                if dest == public and not name.startswith('public/'):
                    continue
                target = dest / key / name
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                target.write_bytes(data)
        (dest / 'ids.json').write_text(json.dumps(list(cases)) + '\n')
    return list(cases)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('r5', 'r6', 'out', 'public'):
        parser.add_argument('--' + field, type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(export(**vars(args))))
