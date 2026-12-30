"""Freeze before generation, isolate each prediction, seal both orders before scoring."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from tools.v14.preflight import snapshot
from tools.v14r3.agent import ROOT, MODULES, POLICY, digest, encoded, execute, packet, read, require, save

SCHEDULE={'fresh':72,'open_set':36,'history':2}


def registration():
    paths=set(MODULES) | {Path('aicflow'),Path('configs/v1.4/r3/open.json'),POLICY.relative_to(ROOT)}
    paths.update(Path('tools')/name for name in ('v14/isolate.py','v14/preflight.py','v14r2/isolation.py'))
    paths.add(Path('runtime/localization/ranking_forensics.py'))
    for name in ('agent','study',*SCHEDULE):
        paths.add(Path('tools/v14r3')/(name+'.py'))
    return dict(programs={str(p):digest(ROOT/p) for p in sorted(paths)},schedule=SCHEDULE,
                tools=snapshot(),training=False,model_sessions=0)


def lock(root):
    root.mkdir(mode=0o700,parents=True)
    save(root/'lock.json',registration())


def verify(root):
    require(read(root/'lock.json')==registration(),'code, design or tool drift')


def generate(root):
    from tools.v14r3 import fresh, history, open_set
    labels={}
    schedule=set()
    for module in (fresh,open_set,history):
        group=module.__name__.split('.')[-1]
        n=0
        for item in module.cases():
            n+=1
            identity=(group,item['family'],item['pair'],item['variant'])
            require(identity not in schedule,'duplicate identity')
            schedule.add(identity)
            key=sha256(encoded(identity)).hexdigest()[:24]
            require(key not in labels,'digest collision')
            path=root/'public'/key
            path.mkdir(mode=0o700,parents=True)
            (path/'unit.sv').write_bytes(item['rtl'].encode())
            (path/'bench.sv').write_bytes(item['bench'].encode())
            save(path/'case.json',{k:item[k] for k in ('top','observe','expected')})
            require(item['bench']!=item['hidden_bench'],'duplicate bench')
            require([i for i,(a,b) in enumerate(zip(item['clean'].splitlines(),
                     item['rtl'].splitlines(),strict=True),1) if a!=b]==[item['target']],'wrong delta')
            labels[key]=dict(group=group,inputs=packet(path,'probe'),
                             **{k:item[k] for k in ('target','variant','family','pair','clean',
                                                    'hidden_bench','hidden_expected')})
        require(n==SCHEDULE[group],'wrong schedule')
    save(root/'labels.json',labels)
    save(root/'input_seal.json',dict(labels=digest(root/'labels.json'),lock=digest(root/'lock.json'),
                                    packets={k:v['inputs'] for k,v in labels.items()}))


def manifest(root):
    verify(root)
    seal=read(root/'input_seal.json')
    require(seal['labels']==digest(root/'labels.json') and seal['lock']==digest(root/'lock.json'),
            'input seal changed')
    require({p.name:packet(p,'probe') for p in (root/'public').iterdir()}==seal['packets'],
            'public drift')
    return sorted(seal['packets'])


def validate(root):
    names=manifest(root)
    hashes={}
    for order in ('forward','reverse'):
        base=root/order
        require({p.name for p in base.iterdir()}==set(names),'prediction scope changed')
        for name in names:
            folder=base/name
            receipt=read(folder/'receipt.json')
            h=digest(folder/'result.json')
            require(h==hashes.setdefault(name,h) and receipt['result']==h,'rank drift')
            require(receipt['inputs']==packet(root/'public'/name,'probe') and
                    receipt['policy']==digest(POLICY) and
                    receipt['summary']==digest(folder/'summary.json') and
                    read(folder/'summary.json')==read(folder/'result.json')['report'],'receipt mismatch')
    return dict(count=len(names),lock=digest(root/'lock.json'),inputs=digest(root/'input_seal.json'),
                predictions=sha256(encoded(hashes)).hexdigest(),
                receipts=sha256(encoded([digest(root/o/n/'receipt.json') for o in ('forward','reverse')
                                         for n in names])).hexdigest())


def predict(root,jobs):
    names=manifest(root)
    for order,seq in [('forward',names),('reverse',names[::-1])]:
        def one(name):
            execute(root/'public'/name,root/order/name,'probe')
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            for i,_ in enumerate(pool.map(one,seq),1):
                if i%20==0 or i==len(names):
                    print(order,i,flush=True)
    save(root/'predictions.json',validate(root))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['lock','run','verify'])
    parser.add_argument('root',type=Path)
    parser.add_argument('--jobs',type=int,default=4,choices=range(1,9))
    args=parser.parse_args()
    root=args.root.resolve()
    if args.action=='lock':
        lock(root)
        print(digest(root/'lock.json'))
    elif args.action=='run':
        verify(root)
        generate(root)
        predict(root,args.jobs)
    else:
        require(validate(root)==read(root/'predictions.json'),'predictions changed')
        print('OK')
