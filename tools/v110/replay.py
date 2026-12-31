"""Bind the redacted recount to the original private receipts. No simulation or search."""
import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet
from tools.v17.repair import choose
from tools.v110.evaluate import code_tree, FROZEN, WORKER, reference
from tools.v110.replica.evaluate import VERSION as SECOND, WORKER as LATER
from tools.v110.recount import DOC, recount
from tools.v110.replica.recount import recount as replication


def check(root, which):
    late=which=='replica'
    out=DOC/which
    summary,cases=replication() if late else recount()
    require(read(out/'summary.json')==summary and (out/'cases.csv').read_text()==cases,'recount')
    version,worker=(SECOND,LATER) if late else (FROZEN,WORKER)
    pins=read(out/'pins.json')
    with TemporaryDirectory() as tmp:
        tree=code_tree(Path(tmp)/'frozen',version)
    for k,pin in pins.items():
        data=root/'data'/k
        folder=root/'run'/('r-'+k if late else k+'choices')
        seal=read(folder/'seal.json')
        require(digest(folder/'seal.json')==pin and seal['code']==tree and seal['source']==version
                and seal['worker']==sha256(worker.encode()).hexdigest(),'source drift')
        rows=read(out/(k+'.json'))['rows']
        require(set(read(data/'ids.json'))==rows.keys()==seal['decisions'].keys(),'roster drift')
        for uid,h in seal['decisions'].items():
            receipt = folder/(uid+'.json')
            require(digest(receipt)==h, 'receipt drift')
            raw, row = read(receipt), rows[uid]
            public = data/uid/'public'
            require(packet(public) == raw['inputs'], 'input drift')
            if 'error' in raw:
                require(row == {'error':raw['error']}, 'worker error drift')
                continue
            fixed = reference(data/uid, read(public/'case.json'))
            require(sha256(encoded(fixed)).hexdigest() == row['reference_tree'], 'upstream drift')
            require(raw['simulations'] == row['public_runs'] and
                    all(row[x] == raw[x] for x in ('proxy','prior','generation')), 'candidate drift')
            require(raw['decisions'].keys() == row['arms'].keys(), 'arm drift')
            for arm,choice in raw['decisions'].items():
                item = row['arms'][arm]
                if 'error' in choice:
                    require(choice['error'] == item['error'], 'arm error drift')
                    continue
                trials = item['trials']
                require(choice['attempts'] == [t['hash'] for t in trials]
                        and choice['passing'] == item['public_passes']
                        and all(choice[k] == item[k] for k in ('selected','status','blocked','proxy_pairs'))
                        and all(choice[k] == v for k,v in choose(choice['attempts'],raw['results']).items()),
                        'choice drift')
                for t in trials:
                    key = t['hash']
                    result = raw['results'][key]
                    edits = result['edits']
                    require(sha256(encoded(edits)).hexdigest() == key and choice['kinds'][key] == t['kind']
                            and len(edits) == t['lines'] and len({e['file'] for e in edits}) == t['files']
                            and result.get('wrong_bits') == t['errors']
                            and all(result.get(n)==t[n] for n in ('tree','status','simulations')), 'trial drift')
        print(k, len(rows), 'receipts verified')



if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vault',type=Path)
    args=parser.parse_args()
    for cohort in ('offline','replica'):
        check(args.vault,cohort)
