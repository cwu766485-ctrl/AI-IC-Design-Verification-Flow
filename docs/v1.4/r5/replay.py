"""Rebuild public parent/fix controls from SHA-pinned RTL. No model or private tests."""
from hashlib import sha1, sha256
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from contextlib import nullcontext

sys.path.insert(0, str(Path.cwd()))
from tools.v14r5.packet import identity, measure, sources
from tools.v14r2.spectrum import encoded, require

ROOT = Path(__file__).resolve().parent
SEAL = 'e8f577bcfccc29782fbd6eeaad9af957bf24e68083f78674e020097ba1dc6c81'


def verified(data, checksum):
    require(sha256(data).hexdigest() == checksum, 'content mismatch')
    return data


def control(i, revision, args, plan, mapping):
    meta = mapping[i]
    expected = plan['inputs'][i]
    public = ROOT/'public'/i
    before = revision == 'parent'
    src = 'public/' if before else 'private/rtl/'
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for name in ['bench.sv', 'case.json']:
            (base/name).write_bytes(verified((public/name).read_bytes(), expected['public/'+name]))
        verified((public/'spec.md').read_bytes(), expected['spec.md'])
        case = json.loads((base/'case.json').read_bytes())
        for name in sources(case):
            path = meta['paths'][name]
            require(Path(name).name == name and Path(path).name == name and
                    re.fullmatch(r'[\w.-]+/[\w.-]+',meta['repo']) and
                    re.fullmatch('[a-f0-9]{40}',meta[revision]) and
                    re.fullmatch(r'[\w./-]+',path) and '..' not in path, 'source path')
            if args.archive:
                raw = (args.archive/i/src/name).read_bytes()
            else:
                repo = args.repos/meta['repo']
                raw = subprocess.check_output(['git', '--no-replace-objects', '-C', str(repo),
                    'cat-file', 'blob', meta[revision]+':'+path], timeout=30)
            blob = sha1(b'blob '+str(len(raw)).encode()+b'\x00'+raw).hexdigest()
            require(blob == args.blobs[i][revision][name], 'wrong upstream Git object')
            (base/name).write_bytes(verified(raw, expected[src+name]))
        obs, width = measure(base)
        entry = dict(checked=len(obs), failures=sum(x!=y for x,y in zip(obs,case['expected'],strict=True)),
                     width=width, outcomes=sha256(encoded(obs)).hexdigest(),tree=identity(base))
        name = 'preflight-'+i+'.json'
        frozen = json.loads(verified((ROOT/name).read_bytes(), args.seals[name]))
        key = 'public_original' if before else 'public_fixed'
        require(entry == frozen['checks'][key], 'preflight replay mismatch')
        return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--archive', type=Path, help='local experiment archive, no network')
    source.add_argument('--repos', type=Path, help='root of full Git clones under owner/repo')
    source.add_argument('--fetch', action='store_true', help='download pinned public source into temp dirs')
    parser.add_argument('--project', choices=list('123456'))
    args = parser.parse_args()
    args.seals = json.loads(verified((ROOT/'seal.json').read_bytes(), SEAL))
    plan = json.loads(verified((ROOT/'plan.json').read_bytes(),args.seals['plan.json']))
    args.blobs = json.loads((ROOT/'github-blobs.json').read_bytes())
    mapping = json.loads((ROOT/'projects.json').read_bytes())
    results = {}
    with (tempfile.TemporaryDirectory() if args.fetch else nullcontext()) as tmp:
        for i in plan['order']:
            if args.project and i != args.project:
                continue
            project = mapping[i]
            require(re.fullmatch(r'[A-Za-z0-9_][\w.-]*/[A-Za-z0-9_][\w.-]*',project['repo'])
                    and re.fullmatch('[a-f0-9]{40}',project['fix']), 'repository path')
            if args.fetch:
                args.repos = Path(tmp)
                gitdir = args.repos/project['repo']
                subprocess.run(['git','init','--bare','-q',str(gitdir)],check=True)
                subprocess.run(['git','-C',str(gitdir),'fetch','-q','--depth=2','--no-tags',
                                'https://github.com/'+project['repo']+'.git',project['fix']],
                               check=True,timeout=90)
            if args.repos:
                parent = subprocess.check_output(['git','--no-replace-objects','-C',
                    str(args.repos/project['repo']),'rev-parse',project['fix']+'^1'],timeout=20)
                require(parent.decode().strip()==project['parent'], 'fix does not match parent')
            results[i] = {r:control(i,r,args,plan,mapping) for r in ('parent','fix')}
    print(json.dumps(results,sort_keys=True,indent=2))


if __name__ == '__main__':
    main()
