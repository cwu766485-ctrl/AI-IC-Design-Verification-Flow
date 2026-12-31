"""Rerun only the unmodified, independently mounted V1.11 baseline for parity diagnostics."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess

from tools.v14r2.isolation import read, save, digest
from tools.v14r2.spectrum import require
from tools.v110.cohorts import hashes
from tools.v110.evaluate import isolated
from tools.v111.freeze import install, WORKER, DOC as PRIOR
from tools.v112.freeze import DOC


def replay(folder, root, cohort, jobs):
    ticket = read(DOC/(cohort+'-preflight.json'))
    seal = read(DOC/(cohort+'-seal.json'))
    require(hashes(folder)==ticket['files'], 'data drift')
    with TemporaryDirectory() as temp:
        code = Path(temp)
        install(code,source='solver-r3.json')
        def one(uid):
            raw = root/(uid+'.json')
            require(digest(raw)==seal['decisions'][uid], 'decision drift')
            current = read(raw)
            mode = ticket['checks'][uid]['profile']
            if mode == 'blocked':
                return uid,dict(status='BLOCKED')
            try:
                previous = isolated(folder/uid/'public',code,mode,WORKER)
            except (ValueError,RuntimeError,subprocess.SubprocessError,OSError) as exc:
                return uid,dict(status='BOTH_ERROR' if current.get('error')==type(exc).__name__
                                else 'BASELINE_ERROR',error=type(exc).__name__)
            if 'error' in current:
                return uid,dict(status='MISSING_BASELINE',prior_selected=previous['decisions']['D192'].get('selected'))
            equal = all(current['decisions']['A'+cap]==previous['decisions']['D'+cap]
                        for cap in ('24','192'))
            keys = previous['decisions']['D192']['attempts']
            same = all(previous['results'][k]==current['results'][k] for k in keys)
            return uid,dict(status='MATCH' if equal and same else 'DIFFERENT',attempts=len(keys),
                            decisions=equal,trials=same)
        with ThreadPoolExecutor(jobs) as pool:
            rows = dict(pool.map(one,ticket['projects']))
    return dict(rows=rows,manifest=digest(PRIOR/'solver-r3.json'),seal=digest(DOC/(cohort+'-seal.json')))


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('data',type=Path)
    p.add_argument('run',type=Path)
    p.add_argument('groups',nargs='+')
    p.add_argument('--jobs',type=int,default=4)
    args=p.parse_args()
    for group in args.groups:
        result=replay(args.data/group,args.run/group,group,args.jobs)
        save(DOC/(group+'-parity.json'),result)
        print(group,[r['status'] for r in result['rows'].values()],flush=True)
