"""Independently bind first qualification, provenance, named pairs and A/A controls."""
from hashlib import sha256
from pathlib import Path

from tools.v112.recount import (check, digest, owner, read, repository, validate_audit_checks,
                                validate_blobs)
from tools.v113.recount import DOC, WORKER

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
GROUPS = ('a', 'b', 'topology')


def qualifications(g, ticket, base):
    root = base / g
    selected = read(root / 'selection.json')
    checks, files = ticket['checks'], ticket['files']
    if g == 'topology':
        freeze = read(root / 'freeze.json')
        harness = read(root / 'harness-preflight.json')
        model = read(root / 'preflight.json')
        check(freeze['files'] == files and all(digest(root / f) == h
              for f, h in freeze['recipe_sha256'].items()), 'synthetic fixture drift')
        check(harness['cases'] == checks and model['freeze_sha256'] ==
              harness['freeze_sha256'] == digest(root / 'freeze.json') and
              model['checks_attempted'] == model['checks_passed'] == 3 * len(checks) and
              model['pairs_passed'] == len(selected['designs']) == len(checks) // 2 and
              all(model['pair_equivalence'].values()) and set(model['pair_equivalence']) ==
              {p['repo'] for p in ticket['projects'].values()}, 'synthetic qualification drift')
        return
    check((root / 'selection.sha256').read_text().split() ==
          [digest(root / 'selection.json'), 'selection.json'], 'nomination drift')
    blobs = read(root / 'blobs.json')
    if g == 'a':
        q = read(root / 'qualification-initial.json')
        check(q['selection_sha256'] == digest(root / 'selection.json') and q['files'] == files
              and q['checks'] == checks, 'first qualification drift')
        check({k: v['project'] for k, v in selected.items()} == ticket['projects'] and
              {k: v['sources'] for k, v in selected.items()} == blobs, 'historical A drift')
        # Normalize the *path* of an upstream rename solely for the blob validator.
        # The public packet has the final basename for both copies of the source.
        projects = {}
        for uid, row in selected.items():
            info = row['project']
            paths = info.get('fixed_paths', info['paths'])
            check([Path(p).name for p in paths] == row['files'] and
                  set(info['paths']) == blobs[uid]['parent'].keys(), 'rename mismatch')
            projects[uid] = dict(info, paths=paths)
            old = blobs[uid]['parent']
            blobs[uid]['parent'] = {b: old[a] for a, b in zip(info['paths'], paths, strict=True)}
        ticket = dict(ticket, projects=projects)
    else:
        q = read(root / 'qualification_attempt1.json')
        items = [s.split('  ', 1) for s in (root / 'primary.sha256').read_text().splitlines()]
        check(len(items) == len(files) and {p: h for h, p in items} == files and
              {i: {k: v for k, v in r.items() if k not in ('detail', 'seeds')}
               for i, r in q.items()} == checks, 'first qualification drift')
        cases = {r['id']: r for r in selected['cases']}
        check(len(cases) == len(selected['cases']) and cases.keys() == ticket['projects'].keys()
              and all(info.items() <= cases[i].items() for i, info in ticket['projects'].items())
              and {k: v['blobs'] for k, v in cases.items()} == blobs, 'historical B drift')
    validate_blobs(blobs, ticket)


def screening(doc=DOC, base=FIXTURES):
    audit = read(doc / 'audit.json')
    clusters, projects, pairs = {}, {}, {}
    check(audit['files'].keys() == audit['selection'].keys() == set(GROUPS), 'scope drift')
    for g in GROUPS:
        ticket = read(doc / f'{g}-preflight.json')
        check(audit['selection'][g] == digest(base / g / 'selection.json') and
              ticket['files'] == audit['files'][g] and
              ticket['checks'].keys() == ticket['projects'].keys(), 'fixture mismatch')
        qualifications(g, ticket, base)
        for uid, info in ticket['projects'].items():
            repo = repository(info['repo'])
            clusters.setdefault(repo, []).append(f'v113-{g}-{uid}')
            if g != 'topology':
                check(uid not in projects and repo[0] in
                      ('0123456789abcdefghijklm' if g == 'a' else 'nopqrstuvwxyz'), 'stratum drift')
                projects[uid] = dict(info, group=g, lineage=repo)
            else:
                pair = pairs.setdefault(repo, {})
                check(info['variant'] not in pair, 'duplicate variant')
                pair[info['variant']] = uid
        if g == 'topology':
            for p in pairs.values():
                check(set(p) == {'named', 'anonymous'} and
                      ticket['checks'][p['named']] == ticket['checks'][p['anonymous']], 'pair drift')
    owned = audit['ownership']
    owners = {owner(r) for r in clusters}
    previous = {owner(r) for r in owned['hwe_repositories'] + owned['published_repositories']}
    check(audit['projects'] == projects and audit['pairs'] == pairs and
          owned['status'] == 'PASS' and not owned['findings'] and not owners & previous and
          len(owners) == len(clusters) == len(pairs) + len(projects), 'owner overlap or drift')
    validate_audit_checks(audit, 225, clusters)
    return dict(history=225, cross_checks=len(audit['checks']) - 1,
                natural=len(projects), paired=len(pairs))


def controls(doc=DOC):
    counts = dict(matches=0, blocked=0)
    for g in GROUPS:
        ticket = read(doc / f'{g}-preflight.json')
        path = doc / f'{g}-control.json'
        seal = read(doc / f'{g}-seal.json')
        control = read(path)
        parity = read(doc / f'{g}-parity.json')
        prior = WORKER.replace('v113.worker', 'v112.replica')
        check(control == dict(seal, decisions=control['decisions'], solver=seal['baseline'],
              launcher=sha256(prior.encode()).hexdigest()) and
              parity['control'] == digest(path) and parity['seal'] == digest(doc / f'{g}-seal.json')
              and parity['rows'].keys() == ticket['checks'].keys() == control['decisions'].keys()
              == seal['decisions'].keys(), 'unbound baseline control')
        for uid, row in parity['rows'].items():
            if ticket['checks'][uid]['profile'] == 'blocked':
                check(row == dict(status='BLOCKED'), 'invalid exclusion')
                counts['blocked'] += 1
            else:
                check(row['status'] == 'MATCH' and row['trials'] is True and
                      row['decisions'] is True and 0 <= row['attempts'] <= 192, 'baseline mismatch')
                counts['matches'] += 1
    return counts
