"""Read-only retrospective replay of V1.6 submissions. Never start a model session."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import identity, measure, packet
from tools.v15.trial_check import read
from tools.v16.score import ORDER, PIN, registration
from tools.v161.repair import apply_answer, verified

ARCHIVE = '126484a7479a4f51c0f988d3723c6a65410a86f5d879bc8a20c997cb3d7dd300'


def simulate(folder):
    expected = read(folder / 'case.json')['expected']
    values, width = measure(folder)
    return dict(checked=len(values), width=width, outcomes=sha256(encoded(values)).hexdigest(),
                failures=sum(x != y for x, y in zip(values, expected, strict=True)))


def replay(archive, execute=False):
    manifest = archive / 'SHA256SUMS'
    require(digest(manifest) == ARCHIVE, 'unrecognized archive')
    hashes = {name: h for h, name in (x.split('  ', 1) for x in manifest.read_text().splitlines())}
    base = archive / 'check2'
    root = base / 'trial'
    plan, _ = registration(root, base / 'export/projects.json')
    closed = read(root / 'closed.json', hashes['./check2/trial/closed.json'])
    require(set(closed) == set(ORDER), 'trial size')
    rows = []
    pending = []
    changes = Counter()
    with TemporaryDirectory() as tmp:
        for i, order in ORDER.items():
            pre = read(root / f'preflight-{i}.json')
            group = read(root / f'pair-{i}.json', closed[i])
            require(set(group) == set(order), 'arm scope')
            task = base / i
            seal = plan['inputs'][i]
            require(packet(task / 'public') == {k[7:]: h for k, h in seal.items()
                                                if k.startswith('public/')}, 'public drift')
            for arm in order:
                rec = group[arm]
                key = i + arm
                require(rec['seal'] == PIN and rec['eligible'] is True and rec['project'] == i
                        and rec['arm'] == arm, 'wrong trial')
                answer = read(root / key / 'private/answer.json',
                              hashes[f'./check2/trial/{key}/private/answer.json'])
                candidate = Path(tmp) / key
                shutil.copytree(task / 'public', candidate)
                tree = apply_answer(candidate, answer)
                row = dict(case=i, arm=arm, edits=len(answer['edits']),
                           blank_anchors=sum(not e['before'].strip() for e in answer['edits']),
                           candidate=tree, original_bound=rec['bound'],
                           original_pass=rec['tests_pass'], by_fixture=verified(rec, pre))
                rows.append(row)
                if rec['bound']:
                    require(tree == rec['candidate'], 'changed candidate')
                    row.update(simulations=0, diagnostic=row['by_fixture'])
                else:
                    pending.append((candidate, task, tree, pre, seal, row))
                    row.update(simulations=0, diagnostic=None)
                if row['original_pass'] != row['by_fixture']:
                    changes[arm] += 1
        # Refuse extra experiments if the old set of unbound answers has drifted.
        require(len(pending) == 1 and len(rows) == 24, 'unexpected diagnostic scope')
        if execute:
            for candidate, task, tree, pre, seal, row in pending:
                second = Path(tmp) / 'additional'
                shutil.copytree(candidate, second)
                for name in ('case.json', 'bench.sv'):
                    source = task / 'private' / name
                    require(not source.is_symlink() and digest(source) == seal['private/' + name],
                            'fixture drift')
                    shutil.copyfile(source, second / name)
                require(identity(candidate) == identity(second) == tree, 'not the same patch')
                tests = dict(public=simulate(candidate), extra=simulate(second))
                check = verified(dict(eligible=True, bound=True, **tests), pre)
                row.update(simulations=2, diagnostic=check, replay=tests)
    return dict(version='v161-retrospective-1', source_seal=PIN, archive_sha=ARCHIVE,
                new_sessions=0, new_simulations=sum(row['simulations'] for row in rows),
                unchanged_candidates=sum(r['original_bound'] for r in rows),
                width_differences_by_arm=dict(changes), submissions=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--simulate-unbound', action='store_true',
                        help='run two isolated checks only for the previously unbound candidate')
    args = parser.parse_args()
    print(json.dumps(replay(args.archive, args.simulate_unbound), indent=2, sort_keys=True))
