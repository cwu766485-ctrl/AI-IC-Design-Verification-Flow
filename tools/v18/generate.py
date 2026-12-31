"""Typed local rewrites at actual elaborated source positions, without labels."""
from collections import defaultdict
from pathlib import Path
import re

from pyslang import ast
from tools.v14r5.brief import bind
from tools.v14r5.packet import sources
from tools.v161.repair import _UNSUPPORTED

NAME = re.compile(r'[a-zA-Z_]\w*')
BIT = re.compile(r'[a-zA-Z_]\w*(?:\[\d+\])?')
LOGIC = ('&&', '||')
COMPARE = ('==', '!=', '<', '>', '>=', '<=')
ARITH = ('+', '-', '*', '^', '|', '&', '<<', '>>')


def unwrap(expr):
    while isinstance(expr, ast.ConversionExpression) and expr.isImplicit:
        expr = expr.operand
    return expr


def text(expr):
    return str(expr.syntax).strip() if expr.syntax else ''


def lines(folder, case, driver):
    manager = driver.sourceManager
    data = {(folder/f).resolve():(folder/f).read_bytes() for f in sources(case)}
    output = {'guard':{},'state':{}}

    def replace(node, expr, kind, src=None):
        group = output[kind.split('-')[0]]
        if len(group)>=500:
            return
        loc = node.sourceRange.start if src is None else node.location
        old = text(node) if src is None else src
        if (not old or old==expr or len(expr)>256 or '\n' in old+expr or '\r' in old+expr
                or not manager.isFileLoc(loc)):
            return
        path = Path(str(manager.getFullPath(loc.buffer))).resolve()
        raw = data.get(path)
        i = loc.offset
        if raw is None or not raw.startswith(old.encode(),i):
            return
        lo,hi = raw.rfind(b'\n',0,i)+1,raw.find(b'\n',i)
        hi = len(raw) if hi<0 else hi
        n = manager.getLineNumber(loc)
        if hi-lo>3600 or n!=raw.count(b'\n',0,i)+1:
            return
        before = raw[lo:hi].decode().strip()
        after = (raw[lo:i]+expr.encode()+raw[i+len(old.encode()):hi]).decode().strip()
        if before==after or _UNSUPPORTED.search(after) or '//' in expr or '/*' in expr:
            return
        group.setdefault((path.name,n,after),dict(kind=kind,edit=dict(
            file=path.name,line=n,before=before,after=after)))
    return output, replace


def proposals(folder,case):
    driver,comp,dut = bind(folder.resolve(),case)
    groups, replace = lines(folder,case,driver)

    def module(inst):
        tested, clocks, guards, updates, expressions = [], set(), [], [], []
        local = {p.name:(p.type.bitWidth,p.type.isSigned) for p in inst.body.portList
                 if str(p.direction).endswith('.In') and p.type.isIntegral and NAME.fullmatch(p.name)}

        visible = set(local)
        for entry in inst.body:
            if (isinstance(entry,(ast.NetSymbol,ast.VariableSymbol)) and
                    entry.type.isIntegral and NAME.fullmatch(entry.name)):
                visible.add(entry.name)
        partial = []

        def visit(n):
            if isinstance(n,ast.InstanceSymbol):
                return ast.VisitAction.Skip
            if isinstance(n,ast.GenerateBlockSymbol) and n.isUninstantiated:
                return ast.VisitAction.Skip
            if isinstance(n,ast.SignalEventControl):
                clocks.add(text(n.expr))
                return ast.VisitAction.Skip
            if isinstance(n,(ast.ConditionalStatement,ast.ConditionalExpression)):
                guards.extend(unwrap(c.expr) for c in n.conditions)
                if (isinstance(n,ast.ConditionalStatement) and n.ifFalse is None and
                        len(n.conditions)==1 and isinstance(n.ifTrue,ast.ExpressionStatement)):
                    e = n.ifTrue.expr
                    if (isinstance(e,ast.AssignmentExpression) and e.isNonBlocking and
                            isinstance(e.left,ast.NamedValueExpression) and
                            e.left.type.isIntegral and e.left.type.bitWidth==1):
                        partial.append((n,e))
            if isinstance(n,ast.AssignmentExpression) and n.isNonBlocking:
                if isinstance(n.left,ast.NamedValueExpression) and n.left.type.isIntegral:
                    updates.append((n.left,unwrap(n.right)))
            if isinstance(n,(ast.BinaryExpression,ast.ElementSelectExpression)):
                expressions.append(n)
        inst.body.visit(visit)

        def atom(expr):
            expr = unwrap(expr)
            raw = text(expr)
            if isinstance(expr,ast.UnaryExpression):
                atom(expr.operand)
            elif isinstance(expr,ast.BinaryExpression) and hasattr(expr.syntax,'operatorToken'):
                if expr.syntax.operatorToken.rawText in LOGIC:
                    atom(expr.left)
                    atom(expr.right)
            elif expr.type.isIntegral and expr.type.bitWidth==1 and BIT.fullmatch(raw):
                if raw.split('[')[0] in visible and raw not in clocks:
                    tested.append(raw)

        for g in guards:
            atom(g)
        for e in expressions:
            if isinstance(e,ast.ElementSelectExpression):
                atom(e)
        controls = list(dict.fromkeys(tested+[p for p in local if local[p][0]==1 and p not in clocks]))[:12]
        for g in guards:
            raw = text(g)
            if not raw or len(raw)>128 or not g.type.isIntegral or g.type.bitWidth!=1:
                continue
            for ctrl in controls:
                if raw in (ctrl,'!'+ctrl):
                    continue
                if BIT.fullmatch(raw):
                    replace(g,ctrl,'guard-rebind')
                for op in LOGIC:
                    for sense in (ctrl,'!'+ctrl):
                        lhs = raw if BIT.fullmatch(raw) else f'({raw})'
                        replace(g,f'{lhs} {op} {sense}','guard-compose')

        guard_locs = {g.sourceRange.start for g in guards}
        for n in expressions:
            if isinstance(n,ast.ElementSelectExpression):
                if n.sourceRange.start in guard_locs:
                    continue  # Already handled at the predicate site.
                base, sub = unwrap(n.value), unwrap(n.selector)
                if (isinstance(base,ast.NamedValueExpression) and base.type.isIntegral
                        and base.type.hasFixedRange and text(sub).isdigit()):
                    r = base.type.fixedRange
                    lo,hi = sorted((r.left,r.right))
                    k = int(text(sub))
                    for j in sorted(range(max(lo,k-8),min(hi,k+8)+1),key=lambda x:abs(k-x)):
                        replace(sub,str(j),'state-index')
                continue
            if not hasattr(n.syntax,'operatorToken'):
                continue
            op = n.syntax.operatorToken
            a,b = unwrap(n.left),unwrap(n.right)
            if op.rawText in COMPARE and isinstance(b,ast.IntegerLiteral) and text(a):
                for operator in ('==','!='):
                    replace(n,f'{text(a)} {operator} 0','guard-zero')
            if op.rawText in ARITH:
                for alt in ARITH:
                    replace(op,alt,'state-alu',op.rawText)
            if op.rawText in LOGIC:
                for side in (a,b):
                    if text(side) and side.type.isIntegral and side.type.bitWidth==1:
                        replace(n,text(side),'guard-project')

        writers = defaultdict(list)
        for left,right in updates:
            if NAME.fullmatch(text(left)) and text(right):
                writers[left.symbol.hierarchicalPath].append(text(right))
        # Complete a missing set/clear path without changing an enclosing else binding.
        for cond,write in partial:
            dest,stmt = text(write.left),text(cond)
            rhs = text(unwrap(write.right))
            if not (NAME.fullmatch(dest) and stmt.endswith(';') and
                    rhs in ('0','1',"1'b0","1'b1")):
                continue
            opposite = rhs[:-1]+str(1-int(rhs[-1]))
            for ctrl in controls[:6]:
                if ctrl!=text(cond.conditions[0].expr) and ctrl!=dest:
                    update = f'else if ({ctrl}) {dest} <= {opposite};'
                    replace(cond,f'begin {stmt} {update} end','state-complete')

        for left,right in updates:
            dest, rhs = text(left),text(right)
            if not NAME.fullmatch(dest) or not rhs or len(rhs)>160 or not right.type.isIntegral:
                continue
            for alt in dict.fromkeys(writers[left.symbol.hierarchicalPath][:8]):
                replace(right,alt,'state-branch')
            if left.type.bitWidth==1:
                for alt in ('0','1',"1'b0","1'b1",'!'+dest):
                    replace(right,alt,'state-flag')
            else:
                if isinstance(right,(ast.BinaryExpression,ast.NamedValueExpression)):
                    for op in ('+','-'):
                        replace(right,dest+' '+op+' 1','state-step')
                for p in list(local)[:24]:
                    if local[p]==(left.type.bitWidth,left.type.isSigned):
                        replace(right,p,'state-load')
            if rhs!=dest:
                replace(right,dest,'state-hold')
                for c in controls[:6]:
                    replace(right,f'({c} ? {rhs} : {dest})','state-enable')
                    replace(right,f'({c} ? {dest} : {rhs})','state-enable')

    def walk(node):
        if isinstance(node,ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(node,ast.InstanceSymbol):
            module(node)
    dut.visit(walk)
    return [v for group in groups.values() for v in group.values()]
