"""Offline, bounded RTL observations. Never dispatch an agent or change input files."""
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re
import subprocess
import tempfile

from runtime.evidence.evidence_store import EvidenceStore
from tools.v13.drivers import drivers
from pyslang import ast
from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl
from runtime.hardware.signal_dependency import references
from tools.v13.portfolio import ShapeBuilder
from tools.v14r2.spectrum import encoded, require
from tools.v14r3.edits import variants, apply


def elaborate(folder, config):
    """Include continuous net initializers. Variable initial values are not continuous writes."""
    driver,comp,checks=compile_rtl(folder,CompileManifest.from_vcs(folder,**config))
    require(not checks['errors'],'elaboration failed')
    builder=ShapeBuilder(driver.sourceManager,folder)
    root=comp.getRoot()
    graph=builder.build(root)

    def index(node):
        if isinstance(node,ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if not isinstance(node,ast.NetSymbol) or node.initializer is None:
            return
        expr=node.initializer
        source=builder.span(expr)
        if not source or source['path']!='unit.sv':
            return
        destinations=[(node.hierarchicalPath,None)]
        sources=references(expr)
        index=len(graph.constructs)
        graph.constructs.append(dict(kind='ASSIGNMENT',id=index,source=source,guards=[],
                                     target_accesses=destinations,reads=sources,sequential=False,
                                     targets=[node.hierarchicalPath],clocks=[],process=None,
                                     nonblocking=False))
        builder.connect(sources,destinations,'DATA',expr,assignment=index)
    root.visit(index)
    return graph


def digest(data):
    return sha256(data).hexdigest()


def check_case(case, limits):
    require(set(case)=={'top','observe','expected'},'invalid public keys')
    for key in ('top','observe'):
        require(isinstance(case[key],str) and re.fullmatch(r'[A-Za-z_]\w*',case[key]),'invalid symbol')
    expect = case['expected']
    require(isinstance(expect,list) and 0<len(expect)<=limits['checkpoints'] and
            all(type(x) is int and 0<=x<2**4096 for x in expect),'invalid checkpoint values')


def parse(text, size):
    values = []
    width = None
    for row in text.splitlines():
        match = re.fullmatch(r'OBS\s+(\d+)\s+([01]{1,4096})',row.strip())
        require(match and int(match[1])==len(values),'unknown or unordered observation')
        width = width or len(match[2])
        require(len(match[2])==width,'output width drift')
        values.append(int(match[2],2))
    require(len(values)==size,'incomplete observations')
    return values,width


def simulate(text, bench, size, limits):
    """Only for trusted single-file modules and fixed benches in a disposable sandbox."""
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        (folder/'unit.sv').write_text(text)
        (folder/'bench.sv').write_text(bench)
        stage='compile'
        try:
            for stage,argv in [('compile',['iverilog','-g2012','-s','tb','-o','sim','unit.sv','bench.sv']),
                               ('simulate',['vvp','-N','sim'])]:
                with (folder/'stdout').open('wb') as f:
                    proc=subprocess.run(argv,cwd=tmp,stdin=subprocess.DEVNULL,stdout=f,
                                        stderr=subprocess.DEVNULL,timeout=limits['timeout'])
                if proc.returncode:
                    return dict(error=stage.upper())
            raw=(folder/'stdout').read_bytes()
            require(len(raw)<=4*1024*1024,'excess simulator output')
            vals,width=parse(raw.decode(),size)
            return dict(values=vals,width=width,sha256=digest(raw))
        except subprocess.TimeoutExpired:
            return dict(error=stage.upper()+'_TIMEOUT')
        except ValueError:
            return dict(error='OBSERVATION_INVALID')


def effects(expected, before, after):
    require(len(expected)==len(before)==len(after),'checkpoint count drift')
    changed=recovered=regressed=0
    for e,b,a in zip(expected,before,after):
        if b!=e:
            changed+=int(a!=b)
            recovered+=int(a==e)
        else:
            regressed+=int(a!=e)
    return dict(changed=changed,recovered=recovered,regressed=regressed)


def ranking(pool, probes, arm, f, p):
    """Each intervention can only support its own span. Static order breaks score ties."""
    best=defaultdict(int)
    for row in probes:
        if 'error' in row or arm=='S':
            continue
        span=tuple(row['edit']['span'])
        good,loss=row['recovered'],row['regressed']
        if arm=='R':
            strength=good*p-loss*f if p else 0
        else:
            require(arm=='X','invalid control')
            changed=row['changed']
            strength=Fraction(changed**2,max(1,changed+loss))
        best[span]=max(best[span],strength)
    def key(span):
        return -best[span],pool[span]['priority']
    groups=[]
    n=0
    for _,same in groupby(sorted(pool,key=key),key=key):
        spans=sorted(same)
        n+=len(spans)
        groups.append(dict(tail=n,spans=spans))
    return groups


def admit(raw, limits):
    chosen={}
    lines=set()
    for _,same in groupby(sorted(raw,key=lambda k:raw[k]['priority']),key=lambda k:raw[k]['priority']):
        spans=list(same)
        extra={n for path,lo,hi in spans for n in range(lo,hi+1)}
        if len(chosen)+len(spans)<=limits['candidates'] and len(lines|extra)<=limits['lines']:
            chosen.update((k,raw[k]) for k in spans)
            lines.update(extra)
    return chosen


def observe(folder, mode, limits):
    case=json.loads((folder/'case.json').read_text())
    check_case(case,limits)
    expected=case['expected']
    rtl=(folder/'unit.sv').read_bytes().decode()
    bench=(folder/'bench.sv').read_bytes().decode()
    base=simulate(rtl,bench,len(expected),limits)
    report=dict(mode=mode,kind='PUBLIC_CHECKS_ONLY',source_sha256=digest(rtl.encode()),
                bench_sha256=digest(bench.encode()),case_sha256=digest((folder/'case.json').read_bytes()),
                attempts=1,checkpoints=len(expected))
    result=dict(report=report,probes=[],ranks={})
    if 'error' in base:
        report.update(status=base['error'])
        return result
    require(max(expected).bit_length()<=base['width'],'expected value out of range')
    values=base['values']
    bad=[i for i,(a,b) in enumerate(zip(values,expected)) if a!=b]
    f,p=len(bad),len(values)-len(bad)
    report.update(failed=f,passed=p,observation_sha256=base['sha256'],
                  status='NO_FAILURE' if not f else 'REPRODUCED')
    if bad:
        i=bad[0]
        report.update(first_mismatch=dict(checkpoint=i,observed=values[i],expected=expected[i]))
    if mode=='review':
        replacement=(folder/'candidate.sv').read_bytes()
        candidate=simulate(replacement.decode(),bench,len(expected),limits)
        report.update(attempts=2,candidate_sha256=digest(replacement))
        if 'error' in candidate or candidate['width']!=base['width']:
            report.update(status='INVALID_CANDIDATE',reason=candidate.get('error','WIDTH'))
            return result
        effect=effects(expected,values,candidate['values'])
        report.update(**effect,candidate_observation_sha256=candidate['sha256'])
        for title,test in [('first_regression',lambda b,a,e:b==e and a!=e),
                           ('first_remaining',lambda b,a,e:b!=e and a!=e)]:
            for i,(b,a,e) in enumerate(zip(values,candidate['values'],expected)):
                if test(b,a,e):
                    report[title]=dict(checkpoint=i,before=b,after=a,expected=e)
                    break
        report.update(status='REGRESSION' if effect['regressed'] else 'NO_FAILURE' if not f else
                      'PUBLIC_PASS' if effect['recovered']==f else 'INCOMPLETE')
        return result
    if not f or mode=='observe':
        return result
    require(mode=='probe','invalid mode')
    graph=elaborate(folder,dict(argv=['vcs','unit.sv'],rtl_files=['unit.sv'],top=case['top']))
    root=case['top']+'.'+case['observe']
    require(graph.nodes.get(root,{}).get('direction')=='Out' and
            graph.nodes[root]['width']==base['width'],'unbound observation')
    raw,work=drivers(graph,[root],depth=limits['depth'],nodes=limits['states'],edges=limits['edges'])
    pool=admit(raw,limits)
    result['work']=work
    report.update(status='ABSTAIN',reason='NO_PUBLIC_MATCH',pool=len(pool),total_spans=len(raw))
    if not pool:
        report.update(reason='EMPTY_CONE')
        return result
    edits=variants(rtl,pool,limits['edits'])
    plausible={}
    for edit in edits:
        candidate=apply(rtl,edit)
        sha=digest(candidate.encode())
        row=dict(edit=edit,sha256=sha)
        trial=simulate(candidate,bench,len(expected),limits)
        report['attempts']+=1
        result['probes'].append(row)
        if 'error' in trial or trial['width']!=base['width']:
            row.update(error=trial.get('error','WIDTH'))
            continue
        row.update(**effects(expected,values,trial['values']),observations=trial['sha256'])
        if row['recovered']==f and not row['regressed']:
            plausible[sha]=edit
    result['ranks']['S']=ranking(pool,[],'S',f,p)
    for budget in (1,8,limits['edits']):
        for arm in ('X','R'):
            result['ranks'][arm+str(budget)]=ranking(pool,result['probes'][:budget],arm,f,p)
    report.update(plausible=len(plausible),invalid=sum('error' in r for r in result['probes']))
    if work['truncated'] or len(raw)!=len(pool):
        report.update(reason='TRUNCATED')
    elif min(f,p)<2:
        report.update(reason='INSUFFICIENT_CONTRAST')
    elif len(plausible)>1:
        report.update(reason='AMBIGUOUS')
    elif plausible:
        sha,edit=next(iter(plausible.items()))
        store=EvidenceStore(folder)
        ident=store.add_span('unit.sv',edit['line'],edit['line'])
        evidence=dict(id=ident,source=store.resolve(ident),edit=edit,trial_sha256=sha)
        expanded=dict(report,status='HYPOTHESIS',evidence=evidence)
        del expanded['reason']
        if len(encoded(expanded))<=limits['bytes']:
            result['report']=expanded
        else:
            report.update(reason='BYTE_LIMIT')
    return result
