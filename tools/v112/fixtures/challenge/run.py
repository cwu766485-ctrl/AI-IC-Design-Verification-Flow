"""Rebuild or qualify an independent, preselected temporal challenge."""
import argparse
from hashlib import sha1, sha256
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import save
from tools.v14r2.spectrum import require
from tools.v14r5.packet import identity, measure
from tools.v110.preflight import qualify
from tools.v110.replica.observer import record

from tools.v112.fixtures.challenge.benches import BENCHES
from tools.v112.fixtures.challenge.designs import DESIGNS
from tools.v112.fixtures.common import read_selection, repository, verify_data

ROOT = Path(__file__).resolve().parent
SPLITS = ('public', 'private', 'stress')


def sha(raw):
    return sha256(raw).hexdigest()


def git_blob(raw):
    return sha1(f'blob {len(raw)}\0'.encode()+raw, usedforsecurity=False).hexdigest()


def fileset(root):
    return {p.relative_to(root).as_posix():sha(p.read_bytes())
            for p in sorted(root.rglob('*')) if p.is_file()}


def lock():
    frozen = read_selection('challenge')
    require(sha((ROOT/'designs.py').read_bytes()) == frozen['recipes']['designs.py'],
            'mutation recipe changed')
    return frozen


def upstream_bytes(repo, row, path, expected_blob):
    raw = subprocess.check_output(['git', '--no-replace-objects', '-c', 'protocol.allow=never',
                                   '-C', str(repo), 'cat-file', 'blob',
                                   f'{row["revision"]}:{path}'])
    require(git_blob(raw) == expected_blob, 'upstream Git blob changed')
    return raw


def mutate(raw, design):
    candidate = raw.decode()
    for before, after in design.changes:
        require(candidate.count(before) == 1, 'mutation anchor changed')
        candidate = candidate.replace(before, after, 1)
    require(candidate.encode() != raw, 'mutation unchanged')
    return candidate.encode()


def failure(exc):
    stderr = getattr(exc, 'stderr', None)
    return dict(type=type(exc).__name__, message=str(exc),
                **({'stderr':stderr.decode(errors='replace')[-5000:]} if stderr else {}))


def build(data, roots):
    data.mkdir(mode=0o700)
    licenses = data/'export/licenses'
    licenses.mkdir(mode=0o700, parents=True)
    projects, oracles = {}, {}
    for design, row in zip(DESIGNS, lock()['projects'], strict=True):
        uid = row['uid']
        repo = repository(ROOT, roots, row['repo'])
        require(design.repo == row['repo'] and design.mutation == row['mutation'] and
                design.top == row['top'] and list(design.seeds) == row['seeds'], 'case recipe changed')
        project = data/uid
        gold = project/'private/rtl'
        gold.mkdir(mode=0o700, parents=True)
        for split in ('public', 'stress'):
            (project/split).mkdir(mode=0o700)
        unit = Path(design.paths[0]).name
        checkpoints = oracles[uid] = {}
        for path in design.paths:
            name = Path(path).name
            raw = upstream_bytes(repo, row, path, row['paths'][path])
            (gold/name).write_bytes(raw)
            candidate = mutate(raw, design) if name == unit else raw
            (project/'public'/name).write_bytes(candidate)
        license_item = row['license']
        (licenses/f'{uid}.txt').write_bytes(upstream_bytes(repo, row, license_item['path'], license_item['blob']))
        (project/'spec.md').write_text(design.spec+'\n')
        names = [Path(p).name for p in design.paths]
        for index, split in enumerate(SPLITS):
            bench, points = BENCHES[design.top](design.seeds[index], index)
            folder = project/split
            (folder/'bench.sv').write_text(bench)
            case = dict(top=design.top, observe=design.outputs[0], outputs=list(design.outputs),
                        files=names, headers=[], expected=[0]*points)
            try:
                with TemporaryDirectory(dir=data.parent) as tmp:
                    packet = Path(tmp)/'packet'
                    shutil.copytree(gold, packet)
                    (packet/'bench.sv').write_text(bench)
                    save(packet/'case.json', case)
                    case['expected'], width = measure(packet)
                    checkpoints[split] = dict(points=points,width=width,upstream_identity=identity(packet),
                                              expected_sha256=sha(str(case['expected']).encode()))
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                checkpoints[split] = dict(blocked=failure(exc))
                case['expected'] = []
            save(folder/'case.json', case)
        projects[uid] = dict(kind='injected', id=uid, repo=design.repo, cohort='independent-mechanism',
                             reference=row['revision'], upstream_blob=row['paths'][design.paths[0]],
                             paths=list(design.paths), mutation=design.mutation,
                             license=f'licenses/{uid}.txt', license_spdx=license_item['spdx'],
                             license_upstream=license_item, source_sha256=sha((gold/unit).read_bytes()),
                             mutant_sha256=sha((project/'public'/unit).read_bytes()),
                             upstream={Path(p).name:dict(repo=design.repo,ref=row['revision'],
                                                        path=p,blob=row['paths'][p]) for p in design.paths})
    save(data/'ids.json', [row['uid'] for row in lock()['projects']])
    save(data/'export/projects.json', projects)
    return oracles


def check(data, controls, out):
    before = fileset(data)
    receipts = {}
    for uid in controls:
        try:
            if any('blocked' in row for row in controls[uid].values()):
                receipts[uid] = dict(profile='blocked', error='upstream oracle failed', oracles=controls[uid])
            else:
                receipts[uid] = qualify(data/uid, observer=record, strict_replay=False)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            receipts[uid] = dict(profile='blocked', error=failure(exc))
        print(uid, receipts[uid]['profile'], flush=True)
    require(before == fileset(data), 'qualification changed frozen fixture inputs')
    save(out, receipts)
    return receipts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--repos', type=Path, action='append')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    data = args.out.resolve()
    oracles = build(data, args.repos)
    verify_data(data, 'challenge')
    if args.report:
        results = check(data, oracles, args.report)
        if any(row['profile'] == 'blocked' for row in results.values()):
            parser.exit(1, 'One or more frozen fixtures were blocked.\n')


if __name__ == '__main__':
    main()
