"""Post-freeze checks and aggregate evidence. Takes R1 as a fixed cohort index."""
import sys
from collections import Counter,defaultdict
from pathlib import Path
from runtime.phase16 import read,digest
from tools.v12.offline import write
from tools.v12.transfer.score import static,require
from tools.v13.evaluate import table


def validate_sim(root,n,l):
    packet=root/'public'/n/'source'
    oracle=root/'oracle'/n
    mutant=oracle/'mutant'
    fixed=oracle/'corrected'
    a=(mutant/'design.sv').read_text().splitlines()
    b=(fixed/'design.sv').read_text().splitlines()
    require([i for i,(x,y) in enumerate(zip(a,b,strict=True),1) if x!=y]==[l['target']],'site')
    require(digest(packet/'unit.sv')==digest(mutant/'design.sv') and digest(fixed/'design.sv')==l['corrected'],'rtl')
    require(digest(packet/'monitor.sv')==digest(mutant/'bench.sv')==digest(fixed/'bench.sv')==l['stimulus'],'stimulus')
    log=(mutant/'simulate.stdout').read_text().splitlines()
    require(log[0]=='ERROR: bench.sv:11: WAIT_EXPIRED' and 'Time: 430 ' in log[1],'trigger')
    require((fixed/'simulate.stdout').read_text().splitlines()[0]=='EXIT','exit')


def audit(root,out,legacy=None):
    truth=read(root/'truth.json')
    if not legacy:
        fresh=[l for l in truth.values() if l['set']=='fresh']
        require(len(fresh)==192 and len(set(l['family'] for l in fresh))==8,'size')
        require(len(set((l['family'],l['target']) for l in fresh))==96,'sites')
        require(Counter((l['pair'],l['variant']) for l in fresh)==Counter((p,v) for p in set(l['pair'] for l in fresh) for v in ('plain','renamed')),'pair')
    stats=defaultdict(Counter)
    cohorts=defaultdict(Counter)
    metrics=defaultdict(list)
    traces=[]
    for n,l in sorted(truth.items()):
        d=read(root/'forward'/(n+'.json'))
        if not legacy:
            validate_sim(root,n,l)
            require(d.get('detail',{}).get('protocol') in ('loop','deadline'),'binding')
        t=l['target']
        def hit(spans):
            return any(p=='unit.sv' and a<=t<=b for p,a,b in spans)
        def ids(row):
            return set(map(tuple,row['spans']))
        def lines(row):
            return {(p,i) for p,a,b in row['spans'] for i in range(a,b+1)}
        arms=d['arms']
        base=arms['C0']
        if l['set'].startswith('stress'):
            require(len(ids(base))>=int(l['set'][6:]),'undersized')
        for x,y in [('M1','C3'),('M2','C4'),('post','M1')]:
            require(arms[x]==arms[y],'matched drift')
        v=l['variant']
        cohort='all'
        if legacy and v=='renamed':
            cohort='hit48' if hit(arms['C1']['spans']) else 'fit42' if hit(read(legacy/'forward'/(n+'.json'))['support']) else 'absent6'
            if cohort=='absent6':
                traces.append(dict(index=len(traces)+1,support=hit(d['support']),pool=hit(arms['C4']['spans']),two=static(arms['C4'],t,True)['two']))
        for name,row in arms.items():
            q=row['replies']
            require(ids(base)<=ids(row) and len(ids(row))*5<=len(ids(base))*6 and len(lines(row))*5<=6*len(lines(base)),'limits')
            require(q[0]['bytes']<=12000 and q[1]['bytes']<=16000,'E5')
            z=static(row,t,name!='C0')
            require(z['citation_errors']==0,'citation')
            metrics[l['set'],v,name].append(z)
            c=cohorts[l['set'],v,name,cohort]
            c.update(n=1,support=hit(d['support']),pool=z['pool'],two=z['two'],top5=z['top5'])
            b=stats[l['set'],v,name]
            b.update(packets=1,p0=len(ids(base)),p0_lines=len(lines(base)),final=len(ids(row)),final_lines=len(lines(row)),p0_nodes=d['base_nodes'],p0_edges=d['base_edges'],checks=z['checks'])
            for i,r in enumerate(q):
                k=f'max_bytes_{i+1}'
                b[k]=max(b[k],r['bytes'])
            for k in ('nodes','edges'):
                b['post_'+k]+=sum(r[k] for r in d['work'].values())
                for i,s in enumerate(d['slices']):
                    b[f'T{i}_'+k]+=s['work'][k]
                    require(s['work'][k]<=dict(nodes=1200,edges=6000)[k],'work')
    table(out/'budget.csv',[dict(dataset=s,variant=v,arm=a,**b) for (s,v,a),b in sorted(stats.items())])
    table(out/'failure-funnel.csv',[dict(dataset=s,variant=v,arm=a,cohort=h,**b) for (s,v,a,h),b in sorted(cohorts.items())])
    if traces:
        table(out/'six.csv',traces)
    result=dict(packets=len(truth),replay=read(root/'seal.json')['predictions'],citation_errors=0,budget_errors=0,matched_differences=0)
    if legacy:
        result['early_seed_evidence']=False
    else:
        limits=read('configs/v1.3/challenge.json')['gates']
        rates={}
        for v in ['plain','renamed']:
            g=metrics['fresh',v,'C4']
            rates[v]={k:sum(z[k] for z in g)/len(g) for k in ['pool','two','mrr','top5']}
        gap=abs(rates['plain']['pool']-rates['renamed']['pool'])
        result.update(rates=rates,gap=gap,passed=gap<=limits['absolute_pool_gap'] and all(x>=limits[k] for r in rates.values() for k,x in r.items()))
    write(out/'gates.json',result)


if __name__=='__main__':
    audit(*map(Path,sys.argv[1:]))
