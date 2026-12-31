"""Post-selection checks. Hash the actual selected tree and enumerate small leaves."""
import argparse
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from pyslang import ast, syntax
from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v14r5.packet import measure, sources
from tools.v161.repair import apply_answer
from tools.v17.attribution import key


def interface(text):
    if re.search(r'[$#@`\\]', text):
        return None
    tree = syntax.SyntaxTree.fromText(text)
    if tree.root.kind != syntax.SyntaxKind.ModuleDeclaration or not all(
            m.kind in (syntax.SyntaxKind.NetDeclaration, syntax.SyntaxKind.ContinuousAssign)
            for m in tree.root.members):
        return None
    comp = ast.Compilation()
    comp.addSyntaxTree(tree)
    tops = comp.getRoot().topInstances
    if len(tops)!=1 or any(d.isError() for d in comp.getAllDiagnostics()):
        return None
    mod, = tops
    sizes = {'In':0,'Out':0}
    links = []
    for port in mod.body.portList:
        d = port.direction.name
        if (d not in sizes or not port.type.isIntegral or
                not re.fullmatch(r'[a-zA-Z_]\w*',port.name)):
            return None
        links.append((port.name,d,sizes[d],port.type.bitWidth))
        sizes[d] += port.type.bitWidth
    if 0<sizes['In']<=18 and 0<sizes['Out']<=1024:
        return mod.name,links,sizes['In'],sizes['Out']


def exhaust(candidate, reference):
    shape = interface(candidate)
    if shape is None or shape!=interface(reference):
        return dict(status='UNSUPPORTED')
    mod,ports,n,m = shape
    def instance(name):
        bindings = ','.join(f".{port}({'x' if d=='In' else name}[{start} +: {width}])"
                            for port,d,start,width in ports)
        return f"unit_{name} u_{name}({bindings});"
    def rename(text,name):
        text,count = re.subn(r'(\bmodule\s+)'+re.escape(mod)+r'\b',r'\1unit_'+name,text)
        require(count==1,'module binding')
        return text
    bench = f'''module tb;
reg [{n-1}:0] x;
wire [{m-1}:0] a,b;
{instance('a')}
{instance('b')}
integer i,wrong;
initial begin
  wrong=0;
  for(i=0;i<{1<<n};i=i+1) begin
    x=i; #1;
    if ((a !== b) || (^a === 1'bx) || (^b === 1'bx)) wrong=wrong+1;
  end
  $display("OBS 0 %b",wrong);
end
endmodule
'''
    with TemporaryDirectory() as td:
        p=Path(td)
        (p/'unit.sv').write_text(rename(candidate,'a')+'\n'+rename(reference,'b'))
        (p/'bench.sv').write_text(bench)
        save(p/'case.json',dict(files=['unit.sv'],top='unit_a',observe='a',expected=[0]))
        (wrong,),width = measure(p)
        require(width==32 and 0<=wrong<=1<<n,'miter count')
    return dict(status='ALL_BINARY_INPUTS' if wrong==0 else 'DIFFERENT_OR_UNKNOWN',
                vectors=1<<n, inputs=n, outputs=m, differences=wrong)


def inspect(root, choices, scores):
    require(digest(choices/'seal.json')==scores['pin'],'scope changed')
    seal = read(choices/'seal.json')
    require(set(seal['decisions'])==set(scores['rows']),'incomplete')
    rows = {}
    for i,row in scores['rows'].items():
        path=choices/(i+'.json')
        require(digest(path)==seal['decisions'][i],'choice drift')
        receipt=read(path)
        if 'error' in row:
            continue
        vocab={k:{key(e['edit']) for e in v} for k,v in receipt['vocabulary'].items()}
        for arm,entry in row['arms'].items():
            h=entry['selected']
            if not h:
                continue
            require(h==receipt['decisions'][arm]['selected'],'wrong patch')
            edits=receipt['results'][h]['edits']
            provenance=[sorted(k for k,v in vocab.items() if key(e) in v) for e in edits]
            with TemporaryDirectory() as td:
                tmp=Path(td)/'dut'
                shutil.copytree(root/i/'public',tmp)
                tree=apply_answer(tmp,dict(root_cause='Evaluator check',edits=edits))
                require(tree==entry['tree'],'tree drift')
                ref=root/i/'private/rtl'
                diffs=[f for f in sources(read(tmp/'case.json')) if digest(tmp/f)!=digest(ref/f)]
                checks=[exhaust((tmp/f).read_text(),(ref/f).read_text()) for f in diffs] if entry['passed'] else []
                rows[i+'-'+arm]=dict(tree=tree,channels=provenance,different_files=len(diffs),leaves=checks)
    return dict(pin=scores['pin'], rows=rows)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for f in ('root','choices','scores','out'):
        parser.add_argument(f,type=Path)
    args=parser.parse_args()
    save(args.out,inspect(args.root,args.choices,read(args.scores)))
