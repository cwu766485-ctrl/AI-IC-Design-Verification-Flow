"""Bind the redacted recount to the original private receipts. No simulation or search."""
import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet
from tools.v17.repair import choose
from tools.v19.cohorts import bind_group
from tools.v19.evaluate import code_tree, FROZEN, WORKER, reference
from tools.v19.recount import DOC, recount


def check(root, prior):
    summary, cases = recount()
    out = DOC/'offline'
    require(read(out/'summary.json')==summary and (out/'cases.csv').read_text()==cases, 'recount')
    pins = read(out/'pins.json')
    old_pins = read(DOC.parent/'v1.8/offline/pins.json')
    with TemporaryDirectory() as tmp:
        tree = code_tree(Path(tmp)/'frozen')
    for k, data, old in [('a',root/'a',None), ('b',root/'b',None),
                         ('dev',prior/'upstream','upstream'), ('syn',prior/'synthetic','syn')]:
        folder = root/(k+'choices')
        seal = read(folder/'seal.json')
        require(digest(folder/'seal.json') == pins[k] and seal['code'] == tree
                and seal['source'] == FROZEN and seal['worker'] == sha256(WORKER.encode()).hexdigest(),
                'seal or code drift')
        rows = read(out/(k+'.json'))['rows']
        require(set(read(data/'ids.json')) == rows.keys() == seal['decisions'].keys(), 'cohort drift')
        if old:
            previous = prior/(old+'choices')
            require(digest(previous/'seal.json') == old_pins[old], 'previous seal drift')
            history = read(previous/'seal.json')['decisions']
        else:
            bind_group(k, data)
        for uid,h in seal['decisions'].items():
            receipt = folder/(uid+'.json')
            require(digest(receipt)==h, 'receipt drift')
            raw, row = read(receipt), rows[uid]
            public = data/uid/'public'
            require(packet(public) == raw['inputs'], 'input drift')
            if 'error' in raw:
                require(row == {'error':raw['error']}, 'worker error drift')
                continue
            if old:
                base = previous/(uid+'.json')
                require(digest(base) == history[uid], 'baseline receipt drift')
                before = read(base)['decisions']['guided']
                require(all(raw['decisions']['v18'][n] == v for n,v in before.items()), 'prior attempts')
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vault',type=Path)
    parser.add_argument('v18',type=Path)
    args = parser.parse_args()
    check(args.vault,args.v18)
