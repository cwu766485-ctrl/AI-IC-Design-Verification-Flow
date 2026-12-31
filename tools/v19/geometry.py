"""Relate sized counters, count bounds and parameter-derived indexes without names."""
from collections import defaultdict
from pyslang import ast
from tools.v14r5.brief import bind
from tools.v18.generate import unwrap
from tools.v19.source import Source, NAME
from tools.v19.bounds import affine, render


def proposals(folder,case):
    driver,comp,dut=bind(folder.resolve(),case)
    src=Source(folder,case,driver)
    changes=defaultdict(list)
    def module(inst):
        names={n.name for n in inst.body if isinstance(n,ast.ParameterSymbol)
               and n.type.isIntegral and NAME.fullmatch(n.name)}
        if not names:
            return
        def inspect(node):
            if isinstance(node,ast.InstanceSymbol) or (isinstance(node,ast.GenerateBlockSymbol)
                                                       and node.isUninstantiated):
                return ast.VisitAction.Skip
            if (isinstance(node,ast.CallExpression) and node.isSystemCall and
                    node.subroutineName=='$clog2' and len(node.arguments)==1):
                arg=unwrap(node.arguments[0])
                a=affine(src.text(arg),names)
                if a and a[1] in (0,1):
                    changes[inst.hierarchicalPath,a[0],'capacity'].append((arg,render(a[0],1-a[1])))
            if isinstance(node,ast.BinaryExpression) and node.op.name in (
                    'LessThan','GreaterThan','LessThanEqual','GreaterThanEqual','Equality','Inequality'):
                left,right=unwrap(node.left),unwrap(node.right)
                for counter,limit in ((left,right),(right,left)):
                    a=affine(src.text(limit),names)
                    if (not a or not isinstance(counter,ast.NamedValueExpression)
                            or counter.constant is not None or not counter.type.isIntegral):
                        continue
                    for step in (-1,1):
                        changes[inst.hierarchicalPath,a[0],step].append((limit,render(a[0],a[1]+step)))
        inst.body.visit(inspect)
    def walk(n):
        if isinstance(n,ast.GenerateBlockSymbol) and n.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(n,ast.InstanceSymbol) and n.isModule:
            module(n)
    dut.visit(walk)
    for (_,_,kind),edits in changes.items():
        if len(edits)>1:
            src.emit('symbol-limit-group',edits)
        for edit in edits:
            src.emit('symbol-capacity' if kind=='capacity' else 'symbol-limit',[edit])
    return list(src.proposals.values())
