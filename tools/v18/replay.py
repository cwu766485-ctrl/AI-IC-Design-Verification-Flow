"""Check local private receipts without starting another search or simulation."""
import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet
from tools.v17.repair import choose
from tools.v18.evaluate import code_tree, FROZEN, WORKER, ARMS, coverage, targets
from tools.v18.recount import OFF, main as recount


def check(root, previous):
    recount()
    pins=read(OFF/'pins.json')
    with TemporaryDirectory() as tmp:
        source=code_tree(Path(tmp)/'source')
    historical=previous/'synchoices'
    require(digest(historical/'seal.json')==read(OFF.parents[1]/'v1.7/offline/pins.json')['syn'],
            'historical record drift')
    prior=read(historical/'seal.json')['decisions']
    for group,data in [('dev',previous/'synthetic'),('syn',root/'synthetic'),('upstream',root/'upstream')]:
        saved=root/(group+'choices')
        seal=read(saved/'seal.json')
        report=read(OFF/(group+'.json'))
        require(digest(saved/'seal.json')==pins[group] and seal['source']==FROZEN and
                seal['code']==source and seal['worker']==sha256(WORKER.encode()).hexdigest(),
                'source or choices drift')
        require(set(read(data/'ids.json'))==set(seal['decisions'])==set(report['rows']),'scope drift')
        for uid,h in seal['decisions'].items():
            receipt=saved/(uid+'.json')
            require(digest(receipt)==h,'changed receipt')
            raw=read(receipt)
            row=report['rows'][uid]
            require(packet(data/uid/'public')==raw['inputs'],'input drift')
            if 'error' in raw:
                require(row==dict(error=raw['error']),'worker error drift')
                continue
            if group=='dev':
                old=historical/(uid+'.json')
                require(digest(old)==prior[uid] and
                        read(old)['decisions']['joint']['24']==raw['decisions']['v17'],'historical replay drift')
            require(coverage(targets(data/uid),raw['vocabulary'])[0]==row['coverage'],'coverage drift')
            require(raw['simulations']==row['public_runs'] and raw['proxy']==row['proxy'],'cost drift')
            for key,trial in raw['results'].items():
                require(sha256(encoded(trial['edits'])).hexdigest()==key,'edit drift')
            for arm in ARMS:
                choice=raw['decisions'][arm]
                tried=choice['attempts']
                expected=choose(tried,raw['results'])
                meta=row['arms'][arm]
                require(len(tried)==len(set(tried))==meta['attempts'] and
                        choice==dict(attempts=tried,**expected) and
                        (meta['selected'],meta['status'],meta['public_passes'])==
                        (choice['selected'],choice['status'],choice['passing']),'public verdict drift')
                if choice['selected']:
                    require(meta['tree']==raw['results'][choice['selected']]['tree'],'tree drift')
        print(group,len(seal['decisions']),'receipts verified')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vault',type=Path)
    parser.add_argument('v17',type=Path)
    args=parser.parse_args()
    check(args.vault,args.v17)
