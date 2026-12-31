"""Reconstruct and qualify the frozen V1.13 natural B cohort from local Git mirrors."""
from argparse import ArgumentParser
from hashlib import sha1, sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess
from tempfile import NamedTemporaryFile

if __package__:
    from .benches import BUILDERS, SPECS
else:
    from benches import BUILDERS, SPECS

HERE = Path(__file__).resolve().parent
SEAL = '93ab8f0920f9971300645e3d0282ac994b097b0f9868d9ac5eeec5674af532b7'
SPLITS = ('public', 'private', 'stress')


def save(path, value):
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
        json.dump(value, file, sort_keys=True, indent=2)
        file.write('\n')
    Path(file.name).replace(path)


def selection():
    data = (HERE / 'selection.json').read_bytes()
    if sha256(data).hexdigest() != SEAL:
        raise ValueError('Frozen selection digest mismatch')
    return json.loads(data)


def git(repo, *args):
    command = ['git', '--no-replace-objects', '-c', 'protocol.allow=never', '-C', str(repo), *args]
    return subprocess.check_output(command, stderr=subprocess.PIPE)


def mirror(roots, slug, tip):
    for root in roots:
        for relative in (slug, slug.lower(), f'{slug}.git', f'{slug.lower()}.git'):
            candidate = root / relative
            if not candidate.is_dir():
                continue
            try:
                git(candidate, 'cat-file', '-e', f'{tip}^{{commit}}')
            except subprocess.CalledProcessError:
                continue
            return candidate
    raise ValueError(f'No supplied mirror holds the locked tip: {slug}')


def verified_blob(repo, rev, path, expected):
    spec = f'{rev}:{path}'
    payload = git(repo, 'cat-file', 'blob', spec)
    oid = sha1(f'blob {len(payload)}\0'.encode() + payload, usedforsecurity=False).hexdigest()
    receipt = dict(blob=oid, bytes=len(payload), sha256=sha256(payload).hexdigest())
    if git(repo, 'rev-parse', spec).decode().strip() != oid or receipt != expected:
        raise ValueError(f'Locked blob receipt mismatch: {spec}')
    return payload, receipt


def generate(out, roots, checksums, bench_attempt=1):
    pinned = selection()
    builders, specs = BUILDERS, SPECS
    if bench_attempt != 3:
        previous = run_path(str(HERE / 'attempts' / f'benches_attempt{bench_attempt}.py'))
        builders, specs = previous['BUILDERS'], previous['SPECS']
    out.mkdir(mode=0o700)
    (out / 'export').mkdir()
    (out / 'licenses').mkdir()
    projects, checks, receipts = {}, {}, {}
    for row in pinned['cases']:
        uid, slug = row['id'], row['repo']
        repo = mirror(roots, slug, row['tip'])
        actual_parent = git(repo, 'rev-parse', f"{row['fix']}^1").decode().strip()
        if actual_parent != row['parent']:
            raise ValueError('First parent differs from the frozen case')
        history = git(repo, 'rev-list', '--first-parent', row['tip']).splitlines()
        if row['fix'].encode() not in history:
            raise ValueError('Fix is absent from the frozen first-parent history')
        projects[uid] = {key: row[key] for key in ('kind', 'repo', 'lineage', 'parent', 'fix', 'paths')}
        case = out / uid
        names = [Path(path).name for path in row['paths']]
        if len(names) != len(set(names)):
            raise ValueError('Source basenames must be unique')
        checks[uid] = {}
        receipts[uid] = dict(tip=row['tip'], first_parent=actual_parent, evidence=row['evidence'])
        for target, rev in (('public', 'parent'), ('private/rtl', 'fix')):
            folder = case / target
            folder.mkdir(mode=0o700, parents=True)
            checks[uid][rev] = {}
            for path, name in zip(row['paths'], names, strict=True):
                blob, receipt = verified_blob(repo, row[rev], path, row['blobs'][rev][path])
                (folder / name).write_bytes(blob)
                checks[uid][rev][path] = receipt
            receipts[uid][rev] = checks[uid][rev]
        license_rev = row[row['license_ref']]
        license_blob, receipt = verified_blob(repo, license_rev, row['license'], row['license_receipt'])
        (out / 'licenses' / f'{uid}.txt').write_bytes(license_blob)
        receipts[uid]['license'] = dict(file=row['license'], revision=license_rev, spdx=row['spdx'], **receipt)
        (case / 'spec.md').write_text(specs[row['bench']] + '\n', encoding='utf-8')
        files = [n for n in names if n.endswith(('.v', '.sv'))]
        headers = [n for n in names if n.endswith(('.vh', '.svh'))]
        for index, split in enumerate(SPLITS):
            target = case / split
            target.mkdir(mode=0o700, exist_ok=True)
            top, outputs, text, expected = builders[row['bench']](pinned['seeds'][split], index)
            (target / 'bench.sv').write_text(text, encoding='utf-8')
            save(target / 'case.json', dict(files=files, headers=headers, top=top,
                                           observe=outputs[0], outputs=outputs, expected=expected))
    save(out / 'ids.json', list(projects))
    save(out / 'export' / 'projects.json', projects)
    save(out / 'export' / 'blobs.json', receipts)
    if checksums is not None:
        save(checksums, checks)


def preflight(out, report_path):
    from tools.v110.preflight import qualify
    from tools.v110.replica.observer import record

    selected = selection()
    report = {}
    for case in selected['cases']:
        uid = case['id']
        try:
            row = qualify(out / uid, observer=record, strict_replay=False)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            stderr = getattr(error, 'stderr', None)
            detail = stderr.decode(errors='replace') if isinstance(stderr, bytes) else str(stderr or error)
            row = {'profile': 'blocked', 'error': type(error).__name__, 'detail': detail[-1800:]}
        row['seeds'] = selected['seeds']
        report[uid] = row
        save(report_path, report)
        print(f"Case {len(report)}/{len(selected['cases'])} {row['profile']}", flush=True)
    return report


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('generate', 'qualify'))
    parser.add_argument('--out', type=Path, default=HERE / 'data')
    parser.add_argument('--mirror-root', type=Path, action='append', default=[])
    parser.add_argument('--checksums', type=Path, default=HERE / 'blobs.json')
    parser.add_argument('--bench-attempt', type=int, choices=(1, 2, 3), default=1)
    parser.add_argument('--report', type=Path, default=HERE / 'qualification.json')
    args = parser.parse_args()
    if args.action == 'generate':
        if not args.mirror_root:
            parser.error('generate requires --mirror-root')
        generate(args.out, args.mirror_root, args.checksums, args.bench_attempt)
    else:
        report = preflight(args.out, args.report)
        print(f"Qualified {sum(r['profile'] != 'blocked' for r in report.values())}/{len(report)}.")


if __name__ == '__main__':
    main()
