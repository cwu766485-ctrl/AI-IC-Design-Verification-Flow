"""Paired offline comparison on the public R5/R6 development cases. No model calls.

Inputs come from local clones and the original public manifests. Renderer calls
finish before any fixed source is retrieved. Output contains counts and hashes,
never source, traces, fixes, local paths or candidate lines.
"""
import argparse
from difflib import SequenceMatcher
from hashlib import sha1, sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

DOCS = Path(__file__).resolve().parents[2] / 'docs/v1.4'
SEALS = {
    'r5': 'e8f577bcfccc29782fbd6eeaad9af957bf24e68083f78674e020097ba1dc6c81',
    'r6': 'c957103e7a7d14442e73ae4e821a0810845b46df5de1aec4b7e87b98293ee419',
}
# R5's original plan sealed the files, but not these two mapping documents.
R5_PROJECTS = 'e86bde8eb6cc702611e97934ea35f7eef698d5f23203ed1d5b15af54862c8846'
R5_BLOBS = '0bc1a2d37f380226ea74be37ad590ca5f9787b338ad6b7d7b96683be0769d8ae'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def checked(path, digest):
    data = path.read_bytes()
    require(sha256(data).hexdigest() == digest, 'frozen input changed')
    return data


def git(repo, *args):
    # Disallow lazy fetching by partial clones and any network protocol.
    return subprocess.check_output(
        ['git', '--no-replace-objects', '-c', 'protocol.allow=never',
         '-C', str(repo), *args], timeout=20)


def upstream(repo, meta, blobs, revision):
    for name, path in meta['paths'].items():
        data = git(repo, 'cat-file', 'blob', meta[revision] + ':' + path)
        blob = sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        require(blob == blobs[revision][name], 'unexpected Git blob')
        yield name, data


def changed(folder, fixed):
    """Old-side nonempty lines, omitting whole // comments only. No insertion credit."""
    targets = set()
    skipped = inserted = 0
    for name, data in fixed:
        old = (folder/name).read_text().splitlines()
        new = data.decode().splitlines()
        if old == new:
            continue
        for op, lo, hi, start, end in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if op == 'insert':
                inserted += end - start
            if op in ('replace', 'delete'):
                for i in range(lo, hi):
                    if old[i].strip() and not old[i].lstrip().startswith('//'):
                        targets.add((name, i+1))
                    else:
                        skipped += 1
    return targets, dict(excluded_blank_or_comment=skipped, insert_only_lines=inserted)


def references(text, info, files):
    """Count only exact file/line/content matches actually shown in the brief."""
    claimed = {(name, i) for name, rows in info['lines'].items() for i in rows}
    require(len(claimed) == sum(map(len, info['lines'].values())), 'duplicate claims')
    seen, valid = set(), set()
    current = None
    errors = 0
    for line in text.splitlines():
        if line.startswith('File '):
            current = line[5:]
            if current not in files:
                errors += 1
            continue
        if current is None or not line:
            continue
        match = re.fullmatch(r'([1-9][0-9]*) (.*)', line)
        if not match:
            errors += 1
            continue
        n = int(match[1])
        key = current, n
        source = files.get(current, ())
        if key in seen or n > len(source) or match[2] != source[n-1].strip():
            errors += 1
        else:
            valid.add(key)
        seen.add(key)
    errors += len(seen ^ claimed)
    return valid & claimed, errors


def compare(folder, trace, spec, render, targets):
    """targets() is a delayed, evaluation-only read of the upstream fix."""
    from tools.v14r5.packet import packet, sources
    from tools.v14r6 import observe
    case = json.loads((folder/'case.json').read_bytes())
    files = {n: (folder/n).read_text().splitlines() for n in sources(case)}
    seal = packet(folder)
    require(seal == trace['inputs'], 'trace not bound to packet')
    first = next(i for i, (a, b) in enumerate(zip(trace['values'], case['expected'], strict=True))
                 if a != b)
    mask = trace['values'][first] ^ case['expected'][first]
    # Preserve signal order. R6 presents pins in declaration order.
    frozen = json.dumps(trace, separators=(',', ':'), allow_nan=False)
    row = dict(first_mismatch=first, trace_sha=sha256(frozen.encode()).hexdigest())
    hits = {}
    for key, fn in [('r6', observe.render), ('v15', render)]:
        text, info = fn(folder, json.loads(frozen), spec)
        require(packet(folder) == seal, 'packet changed')
        raw = text.encode()
        require(len(raw) == info['bytes'] <= observe.MAX_BRIEF, 'byte accounting')
        lines, errors = references(text, info, files)
        hits[key] = lines
        row[key] = dict(mode=info['mode'], bytes=len(raw), verified_lines=len(lines),
                        citation_errors=errors, brief_sha=sha256(raw).hexdigest(),
                        first_correct=f'First mismatch #{first}, XOR {mask:x},' in text)
    truth, details = targets()
    row.update(details, old_lines=len(truth))
    for key, lines in hits.items():
        row[key]['hits'] = len(lines & truth)
    row.update(lost=len((hits['r6'] - hits['v15']) & truth),
               gained=len((hits['v15'] - hits['r6']) & truth))
    return row


def aggregate(rows):
    result = dict(projects=len(rows), owners=len({r['repo'].split('/')[0] for r in rows}),
                  smaller=sum(r['v15']['bytes'] < r['r6']['bytes'] for r in rows),
                  projects_losing_hits=sum(r['lost'] > 0 for r in rows),
                  projects_gaining_hits=sum(r['gained'] > 0 for r in rows))
    for field in ('old_lines', 'gained', 'lost', 'insert_only_lines', 'excluded_blank_or_comment'):
        result[field] = sum(r[field] for r in rows)
    evaluable = [r for r in rows if r['old_lines']]
    result['evaluable'] = len(evaluable)
    for key in ('r6', 'v15'):
        summary = {f: sum(r[key][f] for r in rows)
                   for f in ('bytes', 'hits', 'verified_lines', 'citation_errors', 'first_correct')}
        summary['any_hit'] = sum(r[key]['hits'] > 0 for r in rows)
        summary['macro_coverage'] = (sum(r[key]['hits']/r['old_lines'] for r in evaluable)
                                     / len(evaluable)) if evaluable else None
        result[key] = summary
    result['byte_reduction'] = 1 - result['v15']['bytes']/result['r6']['bytes']
    return result


def cases(batch, repos, args):
    from tools.v14r6.observe import record
    from tools.v15.focus import render
    audit = DOCS/batch
    seals = json.loads(checked(audit/'seal.json', SEALS[batch]))
    plan = json.loads(checked(audit/'plan.json', seals['plan.json']))
    projects = json.loads(checked(audit/'projects.json', plan.get('projects', R5_PROJECTS)))
    objects = json.loads(checked(audit/'github-blobs.json', plan.get('github_blobs', R5_BLOBS)))
    for i in plan['order']:
        meta = projects[i]
        repo = repos/meta['repo']
        require(git(repo, 'rev-parse', meta['fix']+'^1').decode().strip() == meta['parent'],
                'not a direct parent')
        public = audit/'public'/i
        expected = plan['inputs'][i]
        spec = checked(public/'spec.md', expected['spec.md']).decode()
        name = f'preflight-{i}.json'
        original = json.loads(checked(audit/name, seals[name]))
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ('case.json', 'bench.sv'):
                (folder/name).write_bytes(checked(public/name, expected['public/'+name]))
            for name, data in upstream(repo, meta, objects[i], 'parent'):
                require(sha256(data).hexdigest() == expected['public/'+name], 'parent drift')
                (folder/name).write_bytes(data)
            filename = f'{batch}-{i}.json'
            trace = (json.loads((args.load_traces/filename).read_bytes()) if args.load_traces
                     else record(folder))
            check = original['checks']['public_original']
            outcomes = json.dumps(trace['values'], separators=(',', ':')).encode()
            require(trace['width'] == check['width'] and
                    sha256(outcomes).hexdigest() == check['outcomes'], 'observation drift')
            if args.save_traces:
                with (args.save_traces/filename).open('x') as f:
                    json.dump(trace, f, separators=(',', ':'), allow_nan=False)
            row = compare(folder, trace, spec, render,
                          lambda: changed(folder, upstream(repo, meta, objects[i], 'fix')))
            if batch == 'r6':
                require(row['r6']['brief_sha'] == original['brief_sha'], 'R6 brief drift')
            yield dict(row, batch=batch, case=i, repo=meta['repo'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for batch in SEALS:
        parser.add_argument('--' + batch + '-repos', type=Path, required=True)
    traces = parser.add_mutually_exclusive_group()
    traces.add_argument('--save-traces', type=Path)
    traces.add_argument('--load-traces', type=Path)
    args = parser.parse_args()
    if args.save_traces:
        args.save_traces.mkdir(mode=0o700)
    groups = {b: list(cases(b, getattr(args, b+'_repos'), args)) for b in SEALS}
    rows = [r for group in groups.values() for r in group]
    report = dict(scope='development replay only, no model',
                  label='upstream changed old lines except blanks and //-only comments, including refactors',
                  rows=rows, by_batch={k: aggregate(v) for k, v in groups.items()}, total=aggregate(rows))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
