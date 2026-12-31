"""Regenerate clocked updates from branches, transfer and parameter bindings."""
from collections import defaultdict
from pyslang import ast
from tools.v14r5.brief import bind
from tools.v18.generate import unwrap
from tools.v18.routing import _integer, _same
from tools.v19.blocks import writes
from tools.v19.source import NAME, Source
from tools.v110.state import occurrences, ref


def drivers(proc, body):
    for a in occurrences(proc,ast.AssignmentExpression):
        s=ref(a.left)
        if (s and s.parentScope==body and s.type.isIntegral and not a.isCompound
                and a.isNonBlocking and a.timingControl is None and NAME.fullmatch(s.name)):
            yield s, a


def clocked(body):
    for p in occurrences(body,ast.ProceduralBlockSymbol):
        t=p.body
        if not isinstance(t,ast.TimedStatement):
            continue
        signals=t.timing.events if isinstance(t.timing,ast.EventListControl) else [t.timing]
        if len(signals) in (1,2) and all(isinstance(x,ast.SignalEventControl)
                and x.edge.name in ('PosEdge','NegEdge') and ref(x.expr)
                and x.iffCondition is None for x in signals):
            yield t.stmt


def literal(n):
    n=unwrap(n)
    if isinstance(n,ast.NamedValueExpression) and isinstance(n.symbol,ast.ParameterSymbol):
        return n.symbol


def edges(proc):
    for node in occurrences(proc,ast.ConditionalStatement):
        if len(node.conditions)==1:
            yield unwrap(node.conditions[0].expr),node


def predicates(src,body,procs):
    # Recover a missing register comparison from actual storage of the encoding.
    values=defaultdict(list)
    for proc in procs:
        for s,a in drivers(proc,body):
            param=literal(a.right)
            if param and s not in values[param]:
                values[param].append(s)
    for n in occurrences(body,ast.BinaryExpression):
        if n.op.name=='Equality':
            for a,b in ((n.left,n.right),(n.right,n.left)):
                p,s=literal(b),ref(a)
                if p and s and s.parentScope==body and s not in values[p]:
                    values[p].append(s)
    for proc in procs:
        for n in occurrences(proc,(ast.ConditionalStatement,ast.ConditionalExpression)):
            if len(n.conditions)!=1:
                continue
            g=unwrap(n.conditions[0].expr)
            p=literal(g)
            if p and p.parentScope==body and NAME.fullmatch(p.name):
                for s in values.get(p,[]):
                    if NAME.fullmatch(s.name):
                        src.emit('decode-state',[(g,f'({s.name} == {p.name})')])


def parameters(src,body,procs):
    params=[p for p in body if isinstance(p,ast.ParameterSymbol) and not p.isLocalParam
            and p.type.isIntegral and NAME.fullmatch(p.name)]
    for proc in procs:
        for _,a in drivers(proc,body):
            for leaf in occurrences(a.right,ast.NamedValueExpression):
                p=literal(leaf)
                if not p or p not in params:
                    continue
                for q in params:
                    if p!=q and _same(p.type,q.type) and a.left.type.bitWidth==p.type.bitWidth and str(p.value)!=str(q.value):
                        src.emit('param-peer',[(leaf,q.name)])


def redundant(src,body,procs):
    # A direct earlier default in this list executes on entry to this branch.
    for proc in procs:
        for block in occurrences(proc,ast.StatementList):
            defaults={}
            for stmt in block.list:
                if isinstance(stmt,ast.ConditionalStatement):
                    for arm in [stmt.ifTrue,stmt.ifFalse]:
                        if arm is None:
                            continue
                        for a in writes(arm):
                            s=ref(a.left)
                            if (s in defaults and a.isNonBlocking and a.timingControl is None
                                    and src.text(a.right)!=defaults[s] and src.text(a)):
                                src.emit('suppress-override',[(a,'begin end')])
                for a in writes(stmt) if isinstance(stmt,ast.ExpressionStatement) else []:
                    s=ref(a.left)
                    if s and a.isNonBlocking and a.timingControl is None:
                        defaults[s]=src.text(a.right)


def retire(src,body,procs):
    """Deassertion for repeated acceptance conditions in distinct branches."""
    outputs={p.internalSymbol for p in body.portList if p.direction.name=='Out'}
    group_edits=[]
    for proc in procs:
        history=defaultdict(list)
        for s,a in drivers(proc,body):
            if s in outputs and s.type.bitWidth==1:
                history[s].append(_integer(a.right))
        seen=defaultdict(list)
        for guard,cond in edges(proc):
            refs=tuple(x.symbol for x in occurrences(guard,ast.NamedValueExpression)
                       if ref(x) and ref(x).parentScope==body)
            if len(refs)==1 and refs[0].type.bitWidth==1:
                seen[(refs[0],src.text(guard))].append(cond)
        for (_,raw),group in seen.items():
            if not raw or len(group)<2:
                continue
            for cond in group:
                branch=cond.ifTrue
                if not isinstance(branch,ast.BlockStatement) or not branch.syntax:
                    continue
                begin=branch.syntax.getFirstToken()
                if begin.rawText!='begin' or getattr(branch.syntax,'beginName',None):
                    continue
                assigned={s for s,_ in drivers(branch,body)}
                if not assigned:
                    continue
                for s,values in history.items():
                    if s in assigned or set(values)!={0,1}:
                        continue
                    if any(any(t==s and _integer(a.right)==1 for t,a in drivers(other.ifTrue,body))
                           for other in group if other is not cond):
                        continue
                    group_edits.append((begin,'begin '+s.name+" <= 1'b0;"))
    if 1<len(group_edits)<=8 and len({a.range.start for a,_ in group_edits})==len(group_edits):
        src.emit('retire-group',group_edits)
    for item in group_edits:
        src.emit('retire-flag',[item])


def boundary(src,body,procs):
    for proc in procs:
        for guard,cond in edges(proc):
            for n in occurrences(guard,ast.BinaryExpression):
                raw=src.text(n)
                op=getattr(n.syntax,'operatorToken',None)
                if not op or not raw or len(raw)>144:
                    continue
                original=op.rawText
                for alt in {'<':('<=','=='),'>':('>=','=='),'<=':('<','=='),'>=':('>','=='),
                            '==':('>=','!=','<='),'!=':('==','<','>'),
                            '&&':('||',),'||':('&&',),'&':('|',),'|':('&',)}.get(original,()):
                    src.emit('control-relation',[(op,alt)])
                if original in ('<','<=','>','>=','==','!='):
                    for x,y in ((n.left,n.right),(n.right,n.left)):
                        b=unwrap(y)
                        text=src.text(b)
                        if (not ref(x) or ref(x).type.bitWidth<=1 or not text or len(text)>96
                                or b.constant is None or _integer(b) is None):
                            continue
                        for sign in ('-','+'):
                            src.emit('control-limit',[(b,f'(({text}) {sign} 1)')])
            raw=src.text(guard)
            if raw and guard.constant is None and len(raw)<128:
                alternate=src.text(guard.operand) if isinstance(guard,ast.UnaryExpression) and (
                    guard.op.name in ('LogicalNot','BitwiseNot') and guard.operand.type.bitWidth==1
                ) else f'!({raw})'
                src.emit('control-invert',[(guard,alternate)])


def progress(src,body,procs):
    for proc in procs:
        rows=defaultdict(list)
        for s,a in drivers(proc,body):
            rows[s].append(a)
        for s,items in rows.items():
            for a in items:
                rhs=unwrap(a.right)
                raw=src.text(rhs)
                if not raw or len(raw)>128:
                    continue
                if isinstance(rhs,ast.BinaryExpression) and rhs.op.name in ('Add','Subtract'):
                    if ref(rhs.left) and ref(rhs.left)==s and _integer(rhs.right)==1:
                        src.emit('progress-hold',[(rhs,s.name)])
                        src.emit('progress-wrap',[(rhs,"'0")])
                if isinstance(rhs,ast.IntegerLiteral) and _integer(rhs) in (0,1):
                    new=1-_integer(rhs)
                    src.emit('progress-start',[(rhs,str(new))])
                if literal(rhs):
                    for b in items:
                        other=literal(b.right)
                        if (other and other!=literal(rhs) and other.parentScope==body
                                and _same(literal(rhs).type,other.type)):
                            src.emit('state-destination',[(rhs,other.name)])


def channels(folder,case):
    driver,comp,dut=bind(folder.resolve(),case)
    procs=list(clocked(dut.body))
    result={}
    for gen in (predicates, redundant, retire, parameters, boundary, progress):
        src=Source(folder,case,driver)
        gen(src,dut.body,procs)
        result[gen.__name__]=list(src.proposals.values())
    return result
