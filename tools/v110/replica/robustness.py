"""Post-selection transfer of every selected A/B tree. No new candidate selection."""
import argparse
from hashlib import sha256
from pathlib import Path
from random import Random
import shutil
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.v14r2.isolation import read, digest, save
from tools.v14r2.spectrum import require, encoded
from tools.v14r5.packet import apply_answer,measure,sources
from tools.v110 import history_a,history_b
from tools.v110.compat import profile
from tools.v110.replica.recount import ROOT


def video(index):
    # Exercise polarity combinations absent from the original checker.
    # Drive the same public port contract with different line and frame sizes.
    top,outs,bench,_=history_b.display(0)
    hp,vp=index//2,index%2
    ha,va=12+index,7+index
    bench=bench.replace('.H_ACTIVE(5)',f'.H_ACTIVE({ha})').replace('.V_ACTIVE(3)',f'.V_ACTIVE({va})')
    bench=bench.replace(".HS_POL(1'b0)",f".HS_POL(1'b{hp})").replace(".VS_POL(1'b1)",f".VS_POL(1'b{vp})")
    rows,expected=[],[]
    for count in (17+index,2*(ha+6)*(va+4)+index):
        rows.append("tick(1'b1);")
        expected.append(0)
        rows.append(f"repeat ({count}) tick(1'b0);")
        h=v=0
        hs=vs=0
        for _ in range(count):
            h=(h+1)%(ha+6)
            if h==2:
                hs=hp
                v=(v+1)%(va+4)
                if v==1:
                    vs=vp
                if v==3:
                    vs=1-vp
            if h==4:
                hs=1-hp
            expected.append(hs*4+vs*2+int(h>=6 and v>=4))
    return top,outs,bench.split("tick(1'b1);")[0]+'\n'.join(rows)+history_b.TAIL,expected


def run(root,key,choices):
    module,builders=(history_a,history_a.BUILDERS) if key=='a' else (history_b,history_b.DESIGNS)
    ledger=read(ROOT/(key+'.json'))['rows']
    sealed=choices/'seal.json'
    require(digest(sealed)==read(ROOT/'pins.json')[key],'selection drift')
    results={}
    for uid,build in zip(module.cohort(),builders,strict=True):
        selected={arm:r['selected'] for arm,r in ledger[uid]['arms'].items() if r.get('selected')}
        if not selected:
            continue
        receipt=choices/(uid+'.json')
        require(read(sealed)['decisions'][uid]==digest(receipt),'receipt drift')
        raw=read(receipt)
        rows=[]
        for seed in range(4):
            if build is history_b.display:
                top,ports,bench,expected=video(seed)
            else:
                with patch.object(module,'Random',lambda s:Random(s+1000003*(1+seed))):
                    top,ports,bench,expected=build(2)
            obs={}
            with profile(raw['profile']):
                for version in ['parent','upstream',*sorted(set(selected.values()))]:
                    with TemporaryDirectory() as temp:
                        target=Path(temp)/'packet'
                        shutil.copytree(root/uid/'public',target)
                        case=read(target/'case.json')
                        require(top==case['top'] and ports==case['outputs'],'interface drift')
                        if version=='upstream':
                            for name in sources(case):
                                shutil.copyfile(root/uid/'private/rtl'/name,target/name)
                        elif version!='parent':
                            proposal=raw['results'][version]
                            tree=apply_answer(target,dict(root_cause='Sealed patch',edits=proposal['edits']))
                            require(proposal['tree']==tree,'patch drift')
                        (target/'bench.sv').write_text(bench)
                        (target/'case.json').write_bytes(encoded(dict(case,expected=expected)))
                        values,width=measure(target)
                        obs[version]=dict(errors=sum(x!=y for x,y in zip(values,expected,strict=True)),
                            width=width,sha256=sha256(encoded(values)).hexdigest())
            rows.append(dict(index=seed,bench=sha256(bench.encode()).hexdigest(),points=len(expected),
                             observations=obs))
        results[uid]=dict(selected=selected,rows=rows)
    return results


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('a','b','run','out'):
        p.add_argument(name,type=Path)
    args=p.parse_args()
    save(args.out,{k:run(getattr(args,k),k,args.run/('r-'+k)) for k in 'ab'})
