"""Separate validation of single-clock transfer, earlier development, and injection."""
import argparse
import json
from pathlib import Path
import subprocess

from tools.v14r2.isolation import read,save
from tools.v14r2.spectrum import require
from tools.v110 import evaluate as base
from tools.v110.cohorts import hashes
from tools.v110.preflight import qualify
from tools.v110.replica.observer import record

DOC=base.DOC/'replica'
VERSION='1f265b5edd67148653978c37f298c8a6abb72963'
WORKER=base.WORKER.replace('tools.v110.search','tools.v110.replica.search').replace(
    'tools.v14r6.observe','tools.v110.replica.observer')
LIMITS=dict(legacy24=24,rebuild24=24,legacy192=192,rebuild192=192)


def preflight(root, destination):
    files=hashes(root)
    ids=read(root/'ids.json')
    info=read(root/'export/projects.json')
    require(len(set(ids))==len(ids) and set(ids)==set(info) and
            all(Path(i).name==i and i not in ('.','..') for i in ids),'invalid roster')
    rows={}
    for uid in ids:
        try:
            rows[uid]=qualify(root/uid,observer=record,strict_replay=False)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(uid,type(exc).__name__,str(exc)[:100])
            rows[uid]=dict(profile='blocked',error=type(exc).__name__)
        print(uid,rows[uid]['profile'],flush=True)
    require(files==hashes(root),'preflight drift')
    save(destination,dict(files=files,projects=info,checks=rows))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['preflight','select','verify'])
    p.add_argument('key',choices=['a','b','c','d','inject','e','f','phase'])
    p.add_argument('data',type=Path)
    p.add_argument('--selected',type=Path)
    p.add_argument('--jobs',type=int,default=4)
    args=p.parse_args()
    receipt=DOC/(args.key+'-preflight.json')
    if args.action=='preflight':
        preflight(args.data,receipt)
        return

    def profiles(data,ids):
        info=read(receipt)
        require(info['files']==hashes(data) and set(info['checks'])==set(ids),'manifest drift')
        return {uid:row['profile'] for uid,row in info['checks'].items()}

    config=dict(version=VERSION,worker=WORKER,profiles=profiles)
    if args.action=='select':
        base.select(args.data,args.selected,args.jobs,**config)
    else:
        pin=read(DOC/'pins.json')[args.key]
        result=base.verify(args.data,args.selected,pin,args.jobs,['private','stress'],limits=LIMITS,**config)
        print(json.dumps(result,indent=2,sort_keys=True))


if __name__=='__main__':
    main()
