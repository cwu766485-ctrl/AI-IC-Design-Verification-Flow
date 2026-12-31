"""Time-relative corrections. Generate equations over existing registers and pins only."""
from collections import defaultdict
from itertools import combinations, islice
import operator

from pyslang import ast
from tools.v14r5.brief import bind
from tools.v18.generate import unwrap
from tools.v18.routing import _integer
from tools.v19.gates import observed_outputs
from tools.v19.source import NAME, Source
from tools.v110.state import controls, occurrences, ref, synchronous


def explain(samples, observed, wanted, current):
    """Fit a compact event expression. No constants, cycle numbers or truth tables."""
    if len(wanted)<6 or sum(a!=b for a,b in zip(observed,wanted))<2 or set(wanted)!={0,1}:
        return []
    # In teacher forcing, only the previous state of this exact register is allowed.
    # End-to-end simulation subsequently checks the autonomous recurrence.
    inputs = [*samples,(current,(None,*wanted[:-1]))]
    literals = []
    for name, seq in inputs:
        if len(seq)!=len(wanted) or any(x not in (0,1) for x in seq[1:]):
            continue
        for sign in (False,True):
            lit = ('!' if sign else '')+name
            literals.append((name,lit,tuple(x^int(sign) for x in seq[1:])))
    target=tuple(wanted[1:])
    out=[lit for name,lit,seq in literals if name!=current and seq==target]
    for (a,x,lhs),(b,y,rhs) in combinations(literals,2):
        if a==b or len(set(zip(lhs,rhs)))<3:
            continue
        for op,fn in (('&&',operator.and_),('||',operator.or_),('^',operator.xor)):
            if op=='^' and x.startswith('!'):
                continue
            if all(fn(p,q)==z for p,q,z in zip(lhs,rhs,target)):
                out.append(f'({x} {op} {y})')
    return out[:8]


def changes(src, regs, procs, fields, trace, body, clocks):
    samples = list(islice(controls(body,clocks,trace), 14))
    for symbol,rows in regs.items():
        if symbol.name not in fields or symbol.type.bitWidth!=1 or not NAME.fullmatch(symbol.name):
            continue
        _,actual,wanted=fields[symbol.name]
        fits=explain(samples,actual,wanted,symbol.name)
        updates=rows if len(rows)==1 else [a for a in rows if _integer(unwrap(a.right)) is None]
        if len(updates)!=1:
            continue
        rhs=unwrap(updates[0].right)
        original=src.text(rhs)
        if not original or len(original)>128:
            continue
        for expr in fits:
            if expr!=original:
                src.emit('event-next',[(rhs,expr)])
    # Look for direct transfers with the wrong write enable. Require
    # corroborating changes of data. Ignore cycles where load and hold agree.
    for proc in procs:
        for cond in occurrences(proc,ast.ConditionalStatement):
            if len(cond.conditions)!=1 or cond.ifFalse is not None:
                continue
            guard=unwrap(cond.conditions[0].expr)
            raw=src.text(guard)
            if not raw or len(raw)>96:
                continue
            assignments=occurrences(cond.ifTrue,ast.AssignmentExpression)
            if not assignments or len(assignments)>8:
                continue
            fits=None
            for a in assignments:
                sym,data=ref(a.left),ref(a.right)
                if (not sym or not data or not a.isNonBlocking or sym.name not in fields
                        or sym.parentScope!=body or data.parentScope!=body):
                    continue
                _,actual,wanted=fields[sym.name]
                if actual==wanted:
                    continue
                val=[r.get(data.name) for r in trace['pins']]
                necessary=[i for i in range(1,len(wanted)) if val[i] is not None and val[i]!=wanted[i-1]
                           and wanted[i] in (val[i],wanted[i-1])]
                fire={i for i in necessary if wanted[i]==val[i]}
                if len(necessary)<4 or not fire or len(fire)==len(necessary):
                    continue
                good=[]
                for name,seq in samples:
                    for flag in (0,1):
                        ctrl=('!' if flag else '')+name
                        active={i for i in necessary if seq[i]^flag}
                        if ctrl!=raw and active==fire:
                            good.append(ctrl)
                        if raw in trace['pins'][0] and raw!=name and all(
                                trace['pins'][i][raw] is not None for i in necessary):
                            old={i for i in necessary if trace['pins'][i][raw]}
                            for op,mask in (('&&',old & active),('||',old | active)):
                                if mask==fire and mask!=active and mask!=old:
                                    good.append(f'({raw} {op} {ctrl})')
                fits=good if fits is None else [x for x in fits if x in good]
            for expr in (fits or [])[:6]:
                src.emit('event-write',[(guard,expr)])


def feedback(src,procs,regs):
    """Reconcile the tested endpoint with the value written on the same edge."""
    for proc in procs:
        for cond in occurrences(proc,ast.ConditionalStatement):
            if len(cond.conditions)!=1:
                continue
            guard=unwrap(cond.conditions[0].expr)
            for expr in occurrences(guard,ast.BinaryExpression):
                if expr.op.name not in ('Equality','Inequality','LessThan','LessThanEqual',
                                        'GreaterThan','GreaterThanEqual'):
                    continue
                for lhs,rhs in ((expr.left,expr.right),(expr.right,expr.left)):
                    sym=ref(lhs)
                    if not sym or sym not in regs or sym.type.bitWidth<=1:
                        continue
                    terms=set()
                    for a in regs[sym]:
                        value=unwrap(a.right)
                        if not isinstance(value,ast.BinaryExpression) or value.op.name not in ('Add','Subtract'):
                            continue
                        if ref(value.left) is not None and ref(value.left)==sym and _integer(unwrap(value.right))==1:
                            raw=src.text(value)
                            if raw and len(raw)<=96:
                                terms.add(raw)
                    if len(terms)==1:
                        update,=terms
                        src.emit('event-advance',[(unwrap(lhs),'('+update+')')])


def proposals(folder,case,trace):
    driver,comp,dut=bind(folder.resolve(),case)
    src=Source(folder,case,driver)
    procs,clocks=synchronous(dut.body)
    regs=defaultdict(list)
    for stmt in procs:
        for a in occurrences(stmt,ast.AssignmentExpression):
            sym=ref(a.left)
            if (sym and sym.parentScope==dut.body and sym.type.isIntegral and a.isNonBlocking
                    and not a.isCompound and a.timingControl is None):
                regs[sym].append(a)
    if not regs:
        return []
    fields=observed_outputs(dut,case,trace) if trace.get('probes') else {}
    changes(src,regs,procs,fields,trace,dut.body,clocks)
    feedback(src,procs,regs)
    return list(src.proposals.values())
