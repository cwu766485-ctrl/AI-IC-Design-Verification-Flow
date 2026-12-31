"""Existing-state repairs. Probes are hints for ranking, never proof of a clock edge."""
from collections import Counter, defaultdict
from itertools import islice
import re

from pyslang import ast

from tools.v14r5.brief import bind
from tools.v18.generate import unwrap
from tools.v18.routing import _integer, _same
from tools.v19.gates import observed_outputs
from tools.v19.source import Source, NAME


def ref(expr):
    e = unwrap(expr)
    if isinstance(e, ast.NamedValueExpression) and isinstance(e.symbol, (ast.VariableSymbol, ast.NetSymbol)):
        return e.symbol


def occurrences(n, cls):
    items = []
    def add(x):
        if isinstance(x, (ast.InstanceSymbol, ast.SubroutineSymbol)):
            return ast.VisitAction.Skip
        if isinstance(x,ast.GenerateBlockSymbol) and x.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(x, cls):
            items.append(x)
    n.visit(add)
    return items


def synchronous(body):
    """Only one unambiguous edge. Never import state across timing domains."""
    procs, events = [], set()
    for proc in occurrences(body,ast.ProceduralBlockSymbol):
        b = proc.body
        if not isinstance(b, ast.TimedStatement):
            continue
        if isinstance(b.timing,ast.ImplicitEventControl):
            continue
        if not (isinstance(b.timing,ast.SignalEventControl) and b.timing.edge.name in ('PosEdge','NegEdge')
                and b.timing.iffCondition is None and ref(b.timing.expr)):
            return [], set()
        events.add((b.timing.edge, ref(b.timing.expr)))
        procs.append(b.stmt)
    return (procs, {s for _,s in events}) if len(events)==1 else ([], set())


def controls(body, clocks, trace):
    """Use only existing varying input bits, excluding clock/reset event sources."""
    for p in body.portList:
        if (p.direction.name!='In' or p.internalSymbol in clocks or not NAME.fullmatch(p.name)
                or not p.type.isIntegral or p.type.bitWidth != 1):
            continue
        vals = tuple(row.get(p.name) for row in trace['pins'])
        if set(vals)=={0,1} and min(vals.count(0), vals.count(1))>=2:
            yield p.name, vals


def guarded(gate, raw, default):
    term = raw if NAME.fullmatch(raw) else f'({raw})'
    return f'({gate} ? {term} : {default})'


def transition(src, body, writes, clocks, fields, trace):
    """Infer update/hold and clear events on observable registers, using prior expected state."""
    guards = list(islice(controls(body, clocks, trace), 24))
    groups = defaultdict(list)
    hints = []
    for symbol, assignments in writes.items():
        if symbol.name not in fields or symbol.parentScope != body:
            continue
        width,actual,expected = fields[symbol.name]
        if len(expected)<6 or actual==expected or len(set(expected))<2:
            continue
        updates = [a for a in assignments if _integer(unwrap(a.right)) is None]
        if len(updates)!=1 or len(assignments)>2:
            continue
        a = updates[0]
        rhs = unwrap(a.right)
        raw = src.text(rhs)
        if not raw or len(raw)>160 or not rhs.type.isIntegral or rhs.type.bitWidth!=width:
            continue
        data = ref(rhs)
        # For direct transfers use the observed input. Otherwise the damaged
        # stream is a proxy for update values only, never used to spell an edit.
        vals = [r.get(data.name) for r in trace['pins']] if data and data.parentScope==body else []
        if not vals or None in vals:
            vals = actual
        for ctrl,sampled in guards:
            if ctrl==raw:
                continue
            for polarity in (0,1):
                name = ('!' if polarity else '')+ctrl
                for off,alternative in (('hold',expected[:-1]), ('clear',[0]*(len(expected)-1))):
                    active = [sampled[i]^polarity for i in range(1,len(expected))]
                    pred = [vals[i] if active[i-1] else alternative[i-1] for i in range(1,len(expected))]
                    corrected = sum(x==y and x!=z for x,y,z in zip(expected[1:],pred,actual[1:]))
                    residual = sum(x!=y for x,y in zip(pred,expected[1:]))
                    if corrected<2 or residual*2>sum(x!=y for x,y in zip(actual[1:],expected[1:])):
                        continue
                    default = symbol.name if off=='hold' else "'0"
                    hints.append(((residual, -corrected), (off,name), symbol,
                                  (rhs, guarded(name,raw,default))))
    for _, key, symbol, edit in sorted(hints,key=lambda h:h[0]):
        if symbol not in {s for s,_ in groups[key]}:
            groups[key].append((symbol,edit))
    for (off,_), entries in groups.items():
        edits = [e for s,e in entries]
        if len(edits)>1:
            src.emit('phase-group-'+off, edits)
        for edit in edits:
            src.emit('phase-'+off, [edit])


def pipelines(src, body, writes, procs):
    """Follow nonblocking transfers to replace a stale consumer by the adjacent stage."""
    forward, reverse = defaultdict(list), defaultdict(list)
    for dest, rows in writes.items():
        moves = [a for a in rows if _integer(unwrap(a.right)) is None]
        if len(moves)!=1:
            continue
        source = ref(moves[0].right)
        if (source and source!=dest and source.parentScope==body and _same(source.type,dest.type)
                and NAME.fullmatch(source.name)):
            forward[source].append(dest)
            reverse[dest].append(source)
    targets = []
    for proc in procs:
        for node in occurrences(proc, ast.AssignmentExpression):
            if node.isNonBlocking and ref(node.left) in writes:
                targets.append((ref(node.left),node.right))
        for node in occurrences(proc,ast.ConditionalStatement):
            if len(node.conditions)==1:
                targets.append((None,node.conditions[0].expr))
    for node in occurrences(body,ast.ContinuousAssignSymbol):
        if ref(node.assignment.left):
            targets.append((ref(node.assignment.left),node.assignment.right))
    related = defaultdict(list)
    for dest,rhs in targets:
        for leaf in occurrences(rhs,ast.NamedValueExpression):
            current = ref(leaf)
            if not current or (dest is not None and current==dest) or not src.text(leaf):
                continue
            for kind,pool in (('stage-forward',forward),('stage-bypass',reverse)):
                for other in pool.get(current,[]):
                    if dest is None or other!=dest:
                        related[kind,current,other].append((leaf,other.name))
    for (kind,_,_),edits in related.items():
        if len(edits)>1:
            src.emit(kind+'-group',edits)
        for edit in edits:
            src.emit(kind,[edit])


def stalls(src, body, procs, writes, clocks, trace):
    """Enable a whole transfer group, preserving reset and avoiding concurrent writers."""
    guards = list(islice(controls(body,clocks,trace), 12))
    candidates = []
    for proc in procs:
        assigns = occurrences(proc, ast.AssignmentExpression)
        for a in assigns:
            symbol = ref(a.left)
            if symbol not in writes or not a.isNonBlocking or a.isCompound:
                continue
            rhs = unwrap(a.right)
            raw = src.text(rhs)
            if not raw or len(raw)>128 or _integer(rhs) is not None or raw==symbol.name:
                continue
            # Keep raw part-select widths and existing arithmetic context.
            if not rhs.type.isIntegral or not _same(symbol.type,rhs.type):
                continue
            candidates.append((proc,symbol,rhs,raw))
    used = set()
    for proc in procs:
        for cond in occurrences(proc,ast.ConditionalStatement):
            if len(cond.conditions)==1 and ref(cond.conditions[0].expr):
                used.add(ref(cond.conditions[0].expr).name)
    guards.sort(key=lambda item:item[0] not in used)
    for ctrl,vals in guards:
        if len(set(vals[1:]))<2:
            continue
        for gate in (ctrl,'!'+ctrl):
            grouped = defaultdict(list)
            for proc,symbol,rhs,raw in candidates:
                if raw!=ctrl and ctrl not in NAME.findall(raw):
                    grouped[proc].append((rhs,guarded(gate,raw,symbol.name)))
            for edits in grouped.values():
                if len(edits)>1:
                    src.emit('enable-bundle',edits)
                for edit in edits:
                    src.emit('enable-hold',[edit])


def aligned(src, inst):
    """Recover a minority select within a transaction from a dominant peer guard.

    Compare leaf identities and operator trees. A differing literal in a repeated
    select is permitted. Unrelated selectors and unresolved symbols are excluded.
    """
    groups = defaultdict(list)
    def shape(n):
        n=unwrap(n)
        if isinstance(n,ast.BinaryExpression):
            a,b=shape(n.left),shape(n.right)
            if a and b:
                return n.op.name,a,b
        elif isinstance(n,ast.UnaryExpression):
            v=shape(n.operand)
            if v:
                return n.op.name,v
        elif isinstance(n,ast.IntegerLiteral):
            return ('literal',)
        elif ref(n):
            return ('symbol',ref(n))
    for c in inst.portConnections:
        if c.port.direction.name!='In' or c.expression is None:
            continue
        mux=unwrap(c.expression)
        if isinstance(mux,ast.ConditionalExpression) and len(mux.conditions)==1:
            guard=unwrap(mux.conditions[0].expr)
            sig,raw=shape(guard),src.text(guard)
            if (sig and raw and len(raw)<160 and occurrences(guard,ast.IntegerLiteral)
                    and occurrences(guard,ast.NamedValueExpression)):
                groups[sig].append((guard,raw))
    for rows in groups.values():
        counts=Counter(re.sub(r'\s+','',r) for _,r in rows)
        main,n=counts.most_common(1)[0]
        if n<2 or 2*n<=len(rows) or len(counts)!=2:
            continue
        text=next(r for _,r in rows if re.sub(r'\s+','',r)==main)
        repairs=[(node,text) for node,r in rows if re.sub(r'\s+','',r)!=main]
        if len(repairs)<=8:
            src.emit('peer-select',repairs)


def proposals(folder,case,trace):
    driver,comp,dut=bind(folder.resolve(),case)
    src=Source(folder,case,driver)
    fields=observed_outputs(dut,case,trace) if trace.get('probes') else {}
    procs,clocks=synchronous(dut.body)
    writes=defaultdict(list)
    for proc in procs:
        for a in occurrences(proc,ast.AssignmentExpression):
            dest=ref(a.left)
            if (dest and dest.parentScope==dut.body and a.isNonBlocking and not a.isCompound
                    and a.timingControl is None and dest.type.isIntegral and NAME.fullmatch(dest.name)):
                writes[dest].append(a)
    if writes:
        transition(src,dut.body,writes,clocks,fields,trace)
    for inst in dut.body:
        if isinstance(inst,ast.InstanceSymbol) and inst.isModule:
            aligned(src,inst)
    if writes:
        pipelines(src,dut.body,writes,procs)
        stalls(src,dut.body,procs,writes,clocks,trace)
    return list(src.proposals.values())
