"""Audit all V1.10 nominations against 140 previous public inputs and one another."""
import argparse
from itertools import combinations
from pathlib import Path, PurePosixPath
import re

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v17.split import audit
from tools.v18.cohorts import DOC, repos, synthetic

GITHUB = re.compile(r'https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)', re.ASCII)
SHA = re.compile(r'[0-9a-f]{40}')
UID = re.compile(r'[0-9a-f]{16}')
SPLITS = ('public', 'private', 'stress')
STRICT_BLOCKERS = {
    'f291a71e40c5841f': 'unknown or unordered observation',
    'c80283926aeb1201': 'elaboration failed (UsedBeforeDeclared)',
    '8dcbd5be5c3c2321': 'elaboration failed (UsedBeforeDeclared)',
}


def hashes(root):
    require(root.is_dir() and not root.is_symlink(), 'invalid dataset root')
    files = {}
    for path in sorted(root.rglob('*')):
        require(not path.is_symlink(), 'symlink in dataset')
        if path.is_file():
            require(path.stat().st_nlink == 1, 'non-independent dataset file')
            files[path.relative_to(root).as_posix()] = digest(path)
        else:
            require(path.is_dir(), 'unexpected dataset entry')
    return files


def normalize(repository):
    return repository.casefold().removesuffix('.git')


def owner(repository):
    return normalize(repository).split('/')[0]


def bind_group(group, root, pins):
    require(hashes(root) == pins['files'], 'sample data drift')
    ids = read(root / 'ids.json')
    projects = read(root / 'export/projects.json')
    require(len(ids) == len(set(ids)) == len(projects) == 4 and set(ids) == set(projects),
            'missing projects')
    rows = {}
    repo_names = set()
    for uid in ids:
        info = projects[uid]
        require(UID.fullmatch(uid) and info['kind'] == 'natural' and info['parent'] != info['fix']
                and SHA.fullmatch(info['parent']) and SHA.fullmatch(info['fix']),
                'invalid project identity or commits')
        slug = normalize(info['repo'])
        company = owner(slug)
        require('/' in slug and ('a' <= company[0] <= 'm' if group == 'a' else 'n' <= company[0] <= 'z'),
                'incorrect owner stratum')
        require(slug not in repo_names, 'duplicate repo in sample')
        repo_names.add(slug)
        paths = [PurePosixPath(path) for path in info['paths']]
        require(paths and all(not path.is_absolute() and '..' not in path.parts for path in paths)
                and len({path.name for path in paths}) == len(paths), 'invalid source path')
        require(len({digest(root / uid / split / 'bench.sv') for split in SPLITS}) == 3,
                'duplicate bench')
        precheck = root / uid / 'precheck.json'
        require(precheck.is_file() == (uid not in STRICT_BLOCKERS), 'strict precheck changed')
        require((root / uid / 'selection.json').is_file() == precheck.is_file(),
                'incomplete strict precheck')
        strict = dict(status='PASS') if precheck.is_file() else dict(status='BLOCKED', reason=STRICT_BLOCKERS[uid])
        rows[uid] = dict(info, id=uid, group=group, lineage=slug, strict_precheck=strict)
    return rows


def known_repositories(history):
    hwe = read(DOC / 'v1.6/bench-results.json')['by_repository']
    require(len(hwe) == 6, 'HWE repository list changed')
    published = {normalize(item['repo']) for item in history if item['repo']}
    published_versions = [f'v1.{number}' for number in range(10)] + ['v1.6.1']
    for version in published_versions:
        base = DOC / version
        for report in base.rglob('*.md'):
            published.update(normalize(name) for name in GITHUB.findall(report.read_text(errors='replace')))
    return sorted(normalize(name) for name in hwe), sorted(published)


def ownership(projects, hwe, published):
    findings = []
    for uid, project in projects.items():
        repo = normalize(project['repo'])
        matches = {
            'hwe_owner': [name for name in hwe if owner(name) == owner(repo)],
            'published_owner': [name for name in published if owner(name) == owner(repo)],
            'cohort_owner': [other for other, case in projects.items()
                             if uid != other and owner(case['repo']) == owner(repo)],
            'cohort_lineage': [other for other, case in projects.items()
                               if uid != other and case['lineage'] == project['lineage']],
        }
        findings.extend(dict(id=uid, reason=reason, matches=values)
                        for reason, values in matches.items() if values)
    return dict(status='BLOCKED' if findings else 'PASS', hwe_repositories=hwe,
                published_repositories=published, findings=findings)


def previous(stress, v17, v18, v19):
    prev = read(DOC / 'v1.7/cohorts.json')
    old = read(DOC / 'v1.9/cohorts.json')
    v19_projects = old['projects']
    historical = (repos(v17 / 'staged/dev', prev['previous'], 'a') +
                  repos(v17 / 'staged/live', {i:p['repo'] for i,p in prev['projects'].items()}, 'b') +
                  synthetic(stress, 'c') + synthetic(v17 / 'synthetic', 'd') +
                  synthetic(v18 / 'synthetic', 's') +
                  repos(v18 / 'upstream', old['development'], 'r'))
    for group in ('a','b'):
        former = read(v19 / group / 'export/projects.json')
        require(all(v19_projects[uid] == info for uid, info in former.items()), 'V1.9 input drift')
        historical.extend(repos(v19 / group, {i:p['repo'] for i,p in former.items()}, 'v19-'+group+'-'))
    return historical,old,v19_projects


def screen(stress, v17, v18, v19, a, b, selection):
    historical,old,v19_projects=previous(stress,v17,v18,v19)
    projects = {}
    nominees = []
    for group, root in [('a', a), ('b', b)]:
        entries = bind_group(group, root, selection[group])
        require(not set(projects) & set(entries), 'duplicate nomination id')
        projects.update(entries)
        nominees.extend(repos(root, {i:p['repo'] for i,p in entries.items()}, group+'-', 'test'))
    require(len(historical) == 140 and len(nominees) == len(projects) == 8, 'cohort size drift')
    hwe, published = known_repositories(historical)
    checks = {'history': audit(historical + nominees)}
    for first, second in combinations(nominees, 2):
        checks[first['id']+'_'+second['id']] = audit([dict(first, split='development'), second])
    development = dict(old['development'], **{uid:p['repo'] for uid,p in v19_projects.items()})
    regression = old['regression']
    require(len(development) == 10 and len(regression) == 24, 'reference cohort drift')
    return dict(projects=projects, checks=checks, development=development, regression=regression,
                ownership=ownership(projects, hwe, published))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('stress', 'v17', 'v18', 'v19', 'a', 'b', 'selection', 'out'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--freeze-selection', action='store_true')
    args = parser.parse_args()
    if args.freeze_selection:
        require(not args.selection.exists(), 'selection already frozen')
        save(args.selection, {key:dict(files=hashes(getattr(args, key))) for key in ('a','b')})
    result = screen(args.stress, args.v17, args.v18, args.v19, args.a, args.b, read(args.selection))
    save(args.out, result)
    print(result['checks']['history']['counts'], flush=True)
    print('ownership', result['ownership']['status'], flush=True)
    require(result['ownership']['status'] == 'PASS' and
            all(row['status'] == 'PASS' for row in result['checks'].values()), 'review cohort overlap')
