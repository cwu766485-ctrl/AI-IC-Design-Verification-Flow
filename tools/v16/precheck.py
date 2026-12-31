from pathlib import Path
from hashlib import sha256
from tempfile import TemporaryDirectory
import sys, shutil, json, time, traceback
from tools.v14r5.packet import measure,packet,sources,identity
from tools.v14r6.observe import record, bind
from tools.v15.focus import render
from tools.v14r4.brief import failures
from tools.v14r2.isolation import digest, save, read
from tools.v14r2.spectrum import require, encoded
from pyslang import ast

BASE=Path(sys.argv[1]) if __name__=='__main__' else None

def check(i):
    t=BASE/i
    f=t/'public'
    seal=packet(f)
    case=read(f/'case.json')
    files=sources(case)
    require(set(files)=={p.name for p in (t/'private/rtl').iterdir()},'reference files mismatch')
    driver,comp,dut=bind(f,case)
    instances=[]
    def visit(node):
        if isinstance(node,ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(node,ast.InstanceSymbol):
            instances.append(node.definition.name)
    dut.visit(visit)
    start=time.monotonic()
    trace=record(f)
    bad=failures(case['expected'],trace)
    require(bad,'no public failure')
    text,selection=render(f,trace,(t/'spec.md').read_text())
    second,check=render(f,trace,(t/'spec.md').read_text())
    require((text,selection)==(second,check),'unstable selection')
    checks={}
    for label in ('public','private'):
        for rev in ('original','fixed'):
            with TemporaryDirectory() as tmp:
                folder=Path(tmp)/'test'
                shutil.copytree(f,folder)
                for n in ['case.json','bench.sv']:
                    shutil.copyfile(t/label/n,folder/n)
                if rev=='fixed':
                    for n in files:
                        shutil.copyfile(t/'private/rtl'/n,folder/n)
                vals,width=measure(folder)
                expected=read(folder/'case.json')['expected']
                errors=sum(a!=b for a,b in zip(vals,expected,strict=True))
                if label=='public' and rev=='original':
                    require(vals==trace['values'] and width==trace['width'],'observer changed outputs')
                require((errors>0)==(rev=='original'),'version not discriminated')
                checks[label+'_'+rev]=dict(checked=len(vals),width=width,failures=errors,
                              outcomes=sha256(encoded(vals)).hexdigest(),tree=identity(folder))
    require(packet(f)==seal,'drift')
    result=dict(checks=checks,observer=trace['observer'],pins=len(trace['pins'][0]),
                original_equal=True,mismatches=len(bad),public=len(trace['values']),
                modules=len(set(instances)),instances=len(instances),files=len(case['files']),
                headers=len(case.get('headers',[])),rtl_loc=sum(len((f/n).read_bytes().splitlines()) for n in case['files']),
                header_loc=sum(len((f/n).read_bytes().splitlines()) for n in case.get('headers',[])),
                brief_sha=sha256(text.encode()).hexdigest(),selection_sha=sha256(encoded(selection)).hexdigest(),
                included=sum(map(len,selection['lines'].values())),**{k:v for k,v in selection.items() if k!='lines'})
    for name,x in [('precheck.json',result),('selection.json',selection)]:
        if (t/name).exists(): require(read(t/name)==x,'precheck changed')
        else: save(t/name,x)
    print(i,result['files'],result['rtl_loc'],result['modules'],result['pins'],result['mode'],result['bytes'],result['traversal']['truncated'],[v['failures'] for v in checks.values()],flush=True)
if __name__=='__main__':
    failed=[]
    for i in sys.argv[2:]:
        try: check(i)
        except Exception as e:
            traceback.print_exc()
            if hasattr(e,'stderr'):print(e.stderr[-450:])
            failed.append(i)
    if failed:sys.exit('failed '+','.join(failed))
