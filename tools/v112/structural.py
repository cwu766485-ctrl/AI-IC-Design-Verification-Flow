"""Structural alternatives for unobserved storage. No fitted literals or signal-name rules."""
from collections import defaultdict
from itertools import islice
from pyslang import ast

from tools.v14r5.brief import bind
from tools.v18.generate import unwrap
from tools.v18.routing import _integer, _net
from tools.v19.search import weave
from tools.v19.source import LIMIT, Source, identity
from tools.v110.capture import _names, _effectful, _condition, _local, VALUED
from tools.v110.replica.updates import clocked, drivers
from tools.v110.state import occurrences, ref
from tools.v112 import banks

REL = ('Equality','Inequality','LessThan','LessThanEqual','GreaterThan','GreaterThanEqual')


def _dimension(symbol, src):
    """A width edit must not change sibling declarations or an interface."""
    if not isinstance(symbol,ast.VariableSymbol) or not symbol.syntax:
        return
    decl = symbol.syntax.parent
    dims = getattr(getattr(decl,'type',None),'dimensions',[])
    if (len(dims) != 1 or len(getattr(decl,'declarators',[])) != 1 or
            symbol.type.isSigned or not symbol.type.isSimpleBitVector):
        return
    sel = getattr(dims[0].specifier,'selector',None)
    if getattr(sel,'left',None) is not None and src.text(sel.right) == '0' and src.text(sel.left):
        return sel.left


def _storage(src, dut, procs):
    body = dut.body
    ports = {getattr(p,'internalSymbol',None) for p in body.portList}
    counters = {}
    for proc in procs:
        for sym, assignment in drivers(proc,body):
            rhs = unwrap(assignment.right)
            if (sym in ports or not isinstance(rhs,ast.BinaryExpression) or
                    rhs.op.name not in ('Add','Subtract')):
                continue
            operand = ref(rhs.left)
            if operand is None or operand != sym:
                continue
            high = _dimension(sym, src)
            if high is not None:
                counters[sym] = high
    if not counters:
        return
    # Cover a terminal count that cannot be represented in the current word.
    for item in occurrences(body,ast.BinaryExpression):
        if item.op.name not in REL:
            continue
        for index,bound in ((item.left,item.right),(item.right,item.left)):
            sym = ref(index)
            if sym not in counters:
                continue
            n = _integer(unwrap(bound))
            text = src.text(unwrap(bound))
            if n is None or n < 1 or not text or len(text) > 128:
                continue
            high = counters[sym]
            if n.bit_length() > sym.type.bitWidth and n.bit_length() <= 64:
                src.emit('structural-capacity',[(high,f'$clog2(({text}) + 1) - 1')])
            # Terminal event and storage both depend on a capacity, never a sampled number.
            if n.bit_length() >= sym.type.bitWidth and n > 1:
                src.emit('structural-last-index',[(high,f'$clog2({text}) - 1'),
                                                  (unwrap(bound),f'({text}) - 1')])


def _updates(stmt):
    return [x for x in occurrences(stmt,ast.AssignmentExpression)
            if x.isNonBlocking and not x.isCompound and x.timingControl is None]


def _schedules(src, dut, procs):
    """Expose conflicting priority and partial writes without assuming a register is probed."""
    for proc in procs:
        for block in occurrences(proc,ast.StatementList):
            for first,second in zip(block.list,block.list[1:]):
                if not isinstance(first,ast.ConditionalStatement) or not isinstance(second,ast.ConditionalStatement):
                    continue
                a, b = _condition(first), _condition(second)
                if a is None or b is None or _effectful(a) or _effectful(b) or first.ifFalse is not None:
                    continue
                raw = src.text(a)
                if not raw or not src.text(b):
                    continue
                left = {_net(w.left) for w in _updates(first.ifTrue)} - {None}
                right = {_net(w.left) for w in _updates(second.ifTrue)} - {None}
                if left & right:
                    token = second.syntax.getFirstToken() if second.syntax else None
                    if token and token.rawText == 'if':
                        src.emit('structural-priority',[(token,'else if')])
                    if second.ifFalse is None:
                        src.emit('structural-exclusion',[(a,f'({raw}) && !({src.text(b)})'),
                                                         (b,f'({src.text(b)}) && !({raw})')])
                elif left and right and second.ifFalse is None:
                    # Commit all participating fields together or preserve the prior state.
                    one, two = src.text(a), src.text(b)
                    if one != two and not ({r.symbol for r in _names(a)} & right or
                                           {r.symbol for r in _names(b)} & left):
                        event = f'({one}) && ({two})'
                        src.emit('structural-barrier',[(a,event),(b,event)])
                        src.emit('structural-barrier',[(a,event)])
                        src.emit('structural-barrier',[(b,event)])
        for branch in occurrences(proc,ast.ConditionalStatement):
            other = branch.ifFalse
            if isinstance(other,ast.ConditionalStatement) and branch.syntax:
                token = getattr(getattr(branch.syntax,'elseClause',None),'elseKeyword',None)
                if token and token.rawText == 'else' and _updates(branch.ifTrue) and _updates(other.ifTrue):
                    src.emit('structural-parallel',[(token,' ')])


def _lanes(src, dut, procs):
    inputs = {p.internalSymbol for p in dut.body.portList if isinstance(p,ast.PortSymbol)
              and p.direction.name == 'In' and isinstance(p.internalSymbol,VALUED)
              and _local(dut.body,p.internalSymbol) and banks._vector(p.type)}
    domain = banks._domain(dut,inputs)
    if not domain:
        return
    writes = banks._writes(src,dut,domain)
    if not writes:
        return
    routes, stages = banks._lineage(src,dut.body,writes,inputs)
    if len(stages)<2:
        return
    # Register-group boundaries serve as candidate sinks even when a later
    # combinational or protocol layer obscures them from the public checker.
    groups = defaultdict(set)
    for row in writes:
        groups[banks._event(src,row)].update(row.symbols)
    for targets in islice(groups.values(),32):
        for edits,_ in islice(banks._plans(src,dut.body,writes,targets,routes,stages),32):
            src.emit('structural-bank',edits)
            if len(src.proposals) >= LIMIT:
                return


def _slices(src, dut, procs):
    """Recover packed shifts and offsets using step sizes of the original word."""
    for proc in procs:
        for a in _updates(proc):
            if _effectful(a.right):
                continue
            for sel in occurrences(a.right,ast.RangeSelectExpression):
                sym = ref(sel.value)
                if (not sym or not banks._vector(sym.type) or sel.selectionKind.name != 'Simple'
                        or not _local(dut.body,sym) or not src.text(sel)):
                    continue
                bits = banks._wire(sel,dut.body)
                if not bits or len(bits) > 128 or not all(isinstance(b,tuple) for b in bits):
                    continue
                if any(isinstance(n.symbol,ast.ParameterSymbol) for n in _names(sel)):
                    continue
                size = len(bits)
                for delta in dict.fromkeys((size, -size, 1, -1)):
                    moved = [(s, i+delta) for s,i in bits]
                    if all(0 <= i < s.type.bitWidth for s,i in moved):
                        src.emit('structural-offset',[(sel,banks._format(moved))])
            for cat in occurrences(a.right,ast.ConcatenationExpression):
                parts = list(cat.operands)
                if not 2 <= len(parts) <= 8:
                    continue
                for left,right in zip(parts,parts[1:]):
                    l,r = src.text(left),src.text(right)
                    if l and r and l!=r and max(len(l),len(r))<=100:
                        src.emit('structural-lane-order',[(left,r),(right,l)])


def proposals(folder,case,trace):
    if not trace.get('values') or trace['values']==case['expected']:
        return []
    driver,comp,dut = bind(folder.resolve(),case)
    instances = []
    def visitor(node):
        if isinstance(node,ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(node,ast.InstanceSymbol) and node.isModule:
            if len(instances)>=32:
                return ast.VisitAction.Skip
            instances.append(node)
    dut.visit(visitor)
    queues = []
    for instance in instances:
        procs = list(islice(clocked(instance.body),64))
        if not procs:
            continue
        for generator in (_storage,_schedules,_lanes,_slices):
            src = Source(folder,case,driver)
            generator(src,instance,procs)
            if src.proposals:
                queues.append(src.proposals.values())
    unique={}
    for row in weave(queues):
        unique.setdefault(identity(row['edits']),row)
        if len(unique)==LIMIT:
            break
    return list(unique.values())
