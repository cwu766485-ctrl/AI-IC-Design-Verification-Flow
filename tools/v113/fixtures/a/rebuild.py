"""Rebuild locked historical RTL fixtures offline from local bare Git mirrors."""
import argparse
from hashlib import sha1, sha256
import json
from pathlib import Path
import subprocess
from benches import BUILDERS, SPECS

ROOT = Path(__file__).resolve().parent
SPLITS = ('public','private','stress')


def encoded(value):
    return (json.dumps(value,indent=2,sort_keys=True)+'\n').encode()


def sha(data):
    return sha256(data).hexdigest()


def git(repo,*args):
    return subprocess.check_output(['git','--no-replace-objects','-c','protocol.allow=never',
                                    '-C',str(repo),*args])


def blob(repo,commit,path):
    revision = f'{commit}:{path}'
    data = git(repo,'cat-file','blob',revision)
    oid = sha1(f'blob {len(data)}\0'.encode()+data,usedforsecurity=False).hexdigest()
    if git(repo,'rev-parse','--verify',revision).decode().strip() != oid:
        raise ValueError(f'Git blob verification failed at {revision}')
    return data,dict(blob=oid,bytes=len(data),sha256=sha(data))


def verify_history(repo,row):
    p = row['project']
    origin = git(repo,'remote','get-url','origin').decode().strip().casefold().removesuffix('.git')
    if origin != ('https://github.com/'+p['repo']).casefold():
        raise ValueError('mirror origin mismatch')
    if git(repo,'rev-parse','--is-shallow-repository').strip() != b'false':
        raise ValueError('complete public Git history required')
    if p['parent'] != git(repo,'rev-parse',p['fix']+'^1').decode().strip():
        raise ValueError('first parent mismatch')
    if p['fix'].encode() not in git(repo,'rev-list','--first-parent',row['head']).splitlines():
        raise ValueError('fix absent from pinned first-parent history')


def checked_file(path,content,replay):
    if not replay:
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        with path.open('xb') as stream:
            stream.write(content)
    if path.read_bytes() != content:
        raise ValueError(f'artifact drift at {path.name}')


def selection_from(root=ROOT):
    selection = (root/'selection.json').read_bytes()
    if sha(selection) != (root/'selection.sha256').read_text().split()[0]:
        raise ValueError('selection digest drift')
    return json.loads(selection)


def build(data,mirrors,replay=False):
    projects,receipts,licenses = {},{},{}
    for uid,row in selection_from().items():
        project = row['project']
        projects[uid] = project
        repo = mirrors/project['repo']
        verify_history(repo,row)
        receipts[uid],licenses[uid] = {},{}
        names = row['files']
        for side,rev in (('public','parent'),('private/rtl','fix')):
            revision = project[rev]
            paths = project['paths'] if rev == 'parent' else project.get('fixed_paths',project['paths'])
            receipts[uid][rev] = {}
            for name,path in zip(names,paths,strict=True):
                content,identity = blob(repo,revision,path)
                if row['sources'][rev][path] != identity:
                    raise ValueError(f'locked source identity drift at {path}')
                receipts[uid][rev][path] = identity
                checked_file(data/uid/side/name,content,replay)
            license_path = row['license']['path']
            license_ref = row['license'].get('ref',{}).get(rev,revision)
            content,identity = blob(repo,license_ref,license_path)
            if row['license'][rev] != identity:
                raise ValueError('locked license identity drift')
            licenses[uid][rev] = {'path':license_path,'spdx':row['license']['spdx'],'ref':license_ref,**identity}
            checked_file(data/'licenses'/f'{uid}-{rev}.txt',content,replay)
        builder = row['builder']
        checked_file(data/uid/'spec.md',(SPECS[builder].rstrip()+'\n').encode(),replay)
        for index,side in enumerate(SPLITS):
            top,outputs,bench,expected = BUILDERS[builder](row['seeds'][index],index)
            headers = row.get('headers',[])
            case = dict(top=top,observe=outputs[0],outputs=outputs,expected=expected,
                        files=[f for f in names if f not in headers],headers=headers)
            checked_file(data/uid/side/'case.json',encoded(case),replay)
            checked_file(data/uid/side/'bench.sv',bench.encode(),replay)
    checked_file(data/'ids.json',encoded(list(projects)),replay)
    checked_file(data/'export'/'projects.json',encoded(projects),replay)
    checked_file(ROOT/'blobs.json',encoded(receipts),True)
    checked_file(ROOT/'license-blobs.json',encoded(licenses),True)
    return len(projects)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mirrors',type=Path,required=True,help='bare mirrors arranged as owner/repository')
    parser.add_argument('--data',type=Path,required=True)
    parser.add_argument('--replay',action='store_true')
    args = parser.parse_args()
    print(f'Verified {build(args.data,args.mirrors,args.replay)} historical fixture packets.')


if __name__ == '__main__':
    main()
