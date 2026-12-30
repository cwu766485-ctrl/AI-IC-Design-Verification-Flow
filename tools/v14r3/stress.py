"""Post hoc verification controls. No changes to the registered localization experiment."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from pathlib import Path
import shutil

from tools.v14r3.agent import digest, read, require, save
from tools.v14r3.edits import apply
from tools.v14r3.pair import begin, finish
from tools.v14r3.validation import check_seal


def controls(trial, folder, job):
    index, key, label = job
    source = trial/'public'/key
    pred = read(trial/'forward'/key/'result.json')
    failed = pred['report']['failed']
    base = (source/'unit.sv').read_bytes().decode()
    mixed = [r for r in pred['probes'] if 'error' not in r and r['regressed'] and r['recovered']]
    # Prefer a deceptive all-original-failures-recovered control, then the earliest mixed probe.
    trap = next((r for r in mixed if r['recovered'] == failed), next(iter(mixed), None))
    cases = [('known_correct',label['clean'],'PUBLIC_PASS',failed,0)]
    if trap:
        cases.append(('mixed',apply(base,trap['edit']),'REGRESSION',trap['recovered'],trap['regressed']))
    rows = []
    for kind, rtl, status, recovered, regressed in cases:
        work = folder/key/kind
        packet = work/'input'
        session = work/'session'
        shutil.copytree(source,packet)
        first = begin(packet,session)
        (packet/'candidate.sv').write_bytes(rtl.encode())
        result = finish(packet,session,first['seal'])
        rows.append(dict(group=label['group'],family=label['family'],pair=index,kind=kind,
                    expected=status,observed=result['status'],failed=failed,recovered=recovered,
                    regressed=regressed,attempts=result['attempts'],
                    match=int(first['failed']==failed and result['status']==status and
                              result['recovered']==recovered and result['regressed']==regressed and
                              result['attempts']==2)))
    return rows


def run(trial, folder):
    seal = check_seal(trial)
    labels = read(trial/'labels.json')
    keys = sorted((k for k,v in labels.items() if v['variant']=='plain'),
                  key=lambda k:tuple(labels[k][t] for t in ('group','family','pair')))
    folder.mkdir(mode=0o700, parents=True)
    jobs = [(i,k,labels[k]) for i,k in enumerate(keys,1)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = [row for group in pool.map(lambda job:controls(trial,folder,job),jobs) for row in group]
    require(check_seal(trial)==seal,'changed predictions')
    with (folder/'stress.csv').open('x',newline='') as stream:
        writer=csv.DictWriter(stream, fieldnames=list(rows[0]),lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    save(folder/'stress.json',dict(post_hoc=True, pairs=len(keys), cases=len(rows),
         matched=sum(r['match'] for r in rows), attempts=sum(r['attempts'] for r in rows),
         deceptive=sum(r['kind']=='mixed' and r['failed']==r['recovered'] for r in rows),
         predictions=seal['predictions'], csv=digest(folder/'stress.csv'),
         validation=digest(Path(__file__)), pair=digest(Path(__file__).with_name('pair.py'))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial',type=Path)
    parser.add_argument('folder',type=Path)
    args=parser.parse_args()
    run(args.trial.resolve(),args.folder.resolve())
