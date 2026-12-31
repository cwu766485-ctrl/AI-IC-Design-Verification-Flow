"""Secondary evaluation only. Compare identical trees or enumerate small leaf interfaces."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from pyslang import ast, syntax
from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import measure, sources
from tools.v161.repair import apply_answer


def interface(text):
    if re.search(r'[$#@`\\]', text):
        return None
    tree = syntax.SyntaxTree.fromText(text)
    if tree.root.kind != syntax.SyntaxKind.ModuleDeclaration or not all(
            m.kind in (syntax.SyntaxKind.NetDeclaration, syntax.SyntaxKind.ContinuousAssign)
            for m in tree.root.members):
        return None
    compilation = ast.Compilation()
    compilation.addSyntaxTree(tree)
    tops = compilation.getRoot().topInstances
    if len(tops)!=1 or any(d.isError() for d in compilation.getAllDiagnostics()):
        return None
    mod, = tops
    ins, outs = [], []
    for port in mod.body.portList:
        direction = str(port.direction).split('.')[-1]
        if direction not in ('In','Out') or not port.type.isIntegral:
            return None
        (ins if direction=='In' else outs).append((port.name,port.type.bitWidth))
    n, m = (sum(w for _,w in group) for group in (ins,outs))
    if not (0 < n <= 12 and 0 < m <= 1024):
        return None
    return mod.name, ins, outs, n, m


def compare_leaf(candidate, reference):
    shape = interface(candidate)
    if shape is None or shape != interface(reference):
        return dict(status='UNSUPPORTED')
    top, ins, outs, n, m = shape
    pins = []
    for group, signal in [(ins,'stim'), (outs,'obs')]:
        pos = 0
        for name, width in group:
            pins.append(f'.{name}({signal}[{pos} +: {width}])')
            pos += width
    bench = f'''module tb;
integer i;
reg [{n-1}:0] stim;
wire [{m-1}:0] obs;
{top} dut({','.join(pins)});
initial for (i=0;i<{2**n};i=i+1) begin
  stim=i; #1; $display("OBS %0d %b",i,obs);
end
endmodule
'''
    def simulate(text):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d/'unit.sv').write_text(text)
            (d/'bench.sv').write_text(bench)
            save(d/'case.json',dict(files=['unit.sv'],top=top,observe=outs[0][0],expected=[0]*(2**n)))
            values, width = measure(d)
            require(width==m, 'interface width drift')
            return values
    x, y = simulate(candidate), simulate(reference)
    return dict(status='ALL_BINARY_INPUTS' if x==y else 'COUNTEREXAMPLE', vectors=len(x),
                input_bits=n, output_bits=m, differences=sum(a!=b for a,b in zip(x,y,strict=True)),
                digests=[sha256(encoded(v)).hexdigest() for v in (x,y)])


def verify(root, choices, scores):
    require(scores['pin']==digest(choices/'seal.json'), 'changed cohort')
    seal = read(choices/'seal.json')
    require(set(scores['rows'])==set(seal['decisions']), 'incomplete cohort')
    rows = {}
    for i, row in scores['rows'].items():
        path = choices/(i+'.json')
        require(digest(path)==seal['decisions'][i], 'changed choice')
        record = read(path)
        for arm, result in row.get('arms',{}).items():
            if not result['passed']:
                continue
            method, cap = arm.split('_')
            pick = record['decisions'][method][cap]['selected']
            require(pick==result['selected'], 'wrong patch')
            with TemporaryDirectory() as tmp:
                tmp = Path(tmp)/'copy'
                shutil.copytree(root/i/'public',tmp)
                edits = record['results'][pick]['edits']
                candidate = apply_answer(tmp,dict(root_cause='Post-test comparison',edits=edits))
                require(candidate==result['tree'], 'wrong tree')
                ref = root/i/'private/rtl'
                diffs = [name for name in sources(read(tmp/'case.json')) if digest(tmp/name)!=digest(ref/name)]
                rows[i+'-'+arm] = dict(tree=candidate, different_files=len(diffs),
                    leaves=[compare_leaf((tmp/f).read_text(),(ref/f).read_text()) for f in diffs])
    return dict(pin=scores['pin'], rows=rows)


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for field in ('root','choices','scores'):
        p.add_argument(field,type=Path)
    args = p.parse_args()
    print(json.dumps(verify(args.root,args.choices,read(args.scores)),sort_keys=True,indent=2))
