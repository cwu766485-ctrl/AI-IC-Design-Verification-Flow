"""Parameter-relative endpoints and coordinated changes to packed state dimensions."""
from collections import defaultdict
import re
from pathlib import Path
from pyslang import ast

from tools.v14r5.brief import bind
from tools.v18.routing import _integer, _net, SELECT
from tools.v19.source import Source, NAME

AFFINE = re.compile(r'([A-Za-z_]\w*)\s*(?:([+-])\s*([0-9]+))?')


def affine(text, names):
    m=AFFINE.fullmatch(text)
    if m and m[1] in names:
        return m[1], int(m[3] or '0')*(-1 if m[2]=='-' else 1)


def render(name, offset):
    return name + (f'{offset:+d}' if offset else '')


def generate(folder, case):
    driver,comp,dut=bind(folder.resolve(),case)
    src=Source(folder,case,driver)
    by_file=defaultdict(set)
    groups=defaultdict(list)
    singles=[]
    def module(inst):
        local={s.name for s in inst.body if isinstance(s,ast.ParameterSymbol) and
               s.type.isIntegral and NAME.fullmatch(s.name)}
        if not local:
            return
        for symbol in inst.body:
            if isinstance(symbol,ast.ParameterSymbol) and src.manager.isFileLoc(symbol.location):
                path=Path(str(src.manager.getFullPath(symbol.location.buffer))).resolve()
                if path in src.files:
                    by_file[path.name].update(local)
        # Retain the declared dimension and all left endpoints of this precise net.
        for sym in inst.body:
            if not isinstance(sym,ast.VariableSymbol) or not sym.syntax:
                continue
            decl=sym.syntax.parent
            dims=getattr(getattr(decl,'type',None),'dimensions',[])
            if len(dims)!=1 or len(getattr(decl,'declarators',[]))!=1:
                continue
            sel=getattr(dims[0].specifier,'selector',None)
            if not hasattr(sel,'left') or src.text(sel.right)!='0':
                continue
            part=affine(src.text(sel.left),local)
            if part:
                groups[sym.hierarchicalPath,part[0]].append((sel.left,part[1],True))
        def visit(n):
            if isinstance(n,ast.InstanceSymbol) or (isinstance(n,ast.GenerateBlockSymbol)
                                                    and n.isUninstantiated):
                return ast.VisitAction.Skip
            if not isinstance(n,SELECT):
                return
            sym=_net(n)
            if sym is None or not n.value.type.isPackedArray:
                return
            is_bit=isinstance(n,ast.ElementSelectExpression)
            if not is_bit and n.selectionKind!=ast.RangeSelectionKind.Simple:
                return
            endpoint=n.selector if is_bit else n.left
            part=affine(src.text(endpoint),local)
            if not part:
                return
            spec=src.span(endpoint)
            by_file[spec[0].name].update(local)
            groups[sym.hierarchicalPath,part[0]].append((endpoint,part[1],False))
            if is_bit:
                bounds=n.value.type.fixedRange
                lo,hi=sorted((bounds.left,bounds.right))
                val=_integer(endpoint)
                for delta in (-1,1):
                    if val is not None and lo<=val+delta<=hi:
                        singles.append((endpoint,render(part[0],part[1]+delta)))
        inst.body.visit(visit)

    def walk(n):
        if isinstance(n,ast.GenerateBlockSymbol) and n.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(n,ast.InstanceSymbol) and n.isModule:
            module(n)
    dut.visit(walk)
    for (_,name),spans in groups.items():
        if not any(t[2] for t in spans) or len(spans)<2:
            continue
        for delta in (-1,1):
            src.emit('symbol-resize',[(node,render(name,k+delta)) for node,k,_ in spans])
    for item in singles:
        src.emit('symbol-tap',[item])
    return list(src.proposals.values()),dict(by_file)
