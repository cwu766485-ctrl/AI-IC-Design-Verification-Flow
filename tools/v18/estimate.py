"""Bounded unsigned two-state ranking proxy. Never used for acceptance."""
import operator as op
import re

from pyslang import ast, syntax
from tools.v14r2.spectrum import require
from tools.v17.repair import error_bits

BINARY = dict(Add=op.add,Subtract=op.sub,Multiply=op.mul,
    BinaryAnd=op.and_,BinaryOr=op.or_,BinaryXor=op.xor,
    LogicalAnd=lambda a,b:bool(a) and bool(b),LogicalOr=lambda a,b:bool(a) or bool(b),
    LogicalShiftLeft=lambda a,b:a<<min(b,128),LogicalShiftRight=lambda a,b:a>>min(b,128),
    Equality=op.eq,Inequality=op.ne,LessThan=op.lt,GreaterThan=op.gt,
    LessThanEqual=op.le,GreaterThanEqual=op.ge)
UNARY = dict(LogicalNot=op.not_,BitwiseNot=op.invert,Minus=op.neg,
             BitwiseOr=bool,BitwiseXor=lambda a:a.bit_count()&1)


def named(n):
    require(isinstance(n,ast.NamedValueExpression),'not named')
    return n.symbol.hierarchicalPath


def width(n):
    require(n.type.isIntegral and 1<=n.type.bitWidth<=128,'unsupported width')
    return n.type.bitWidth


def constant(n):
    if isinstance(n,ast.IntegerLiteral):
        require(not n.value.hasUnknown,'unknown literal')
        return int(n.value)
    require(n.constant is not None and not n.constant.value.hasUnknown,'not a known constant')
    return int(n.constant.value)


def expression(n):
    mask = (1<<width(n))-1
    if n.constant is not None or isinstance(n,ast.IntegerLiteral):
        x = constant(n)&mask
        return lambda get:x
    require(not n.type.isSigned,'signed arithmetic')
    if isinstance(n,ast.NamedValueExpression):
        key = named(n)
        return lambda get:get(key)
    if isinstance(n,ast.ConversionExpression):
        a = expression(n.operand)
        return lambda get:a(get)&mask
    if isinstance(n,ast.BinaryExpression):
        a,b,fn = expression(n.left),expression(n.right),BINARY[n.op.name]
        return lambda get:fn(a(get),b(get))&mask
    if isinstance(n,ast.UnaryExpression):
        a,fn = expression(n.operand),UNARY[n.op.name]
        return lambda get:fn(a(get))&mask
    if isinstance(n,ast.ConditionalExpression):
        require(len(n.conditions)==1,'multi-condition')
        cond,a,b=expression(n.conditions[0].expr),expression(n.left),expression(n.right)
        return lambda get:a(get) if cond(get) else b(get)
    if isinstance(n,(ast.RangeSelectExpression,ast.ElementSelectExpression)):
        r = n.value.type.fixedRange
        require(r.right==0 and r.left>=0,'noncanonical select')
        if isinstance(n,ast.RangeSelectExpression):
            require(n.selectionKind.name=='Simple','indexed slice')
            bit = constant(n.right)
        else:
            bit = constant(n.selector)
        require(0<=bit and bit+width(n)<=width(n.value),'out of range')
        a = expression(n.value)
        return lambda get:(a(get)>>bit)&mask
    if isinstance(n,ast.ConcatenationExpression):
        parts = [(expression(p),width(p)) for p in n.operands]
        def concat(get):
            result = 0
            for fn,bits in parts:
                result = (result<<bits)|fn(get)
            return result
        return concat
    raise ValueError('unsupported expression '+str(n.kind))


def statement(n,targets):
    if n is None or isinstance(n,ast.EmptyStatement):
        return lambda get,updates:None
    if isinstance(n,ast.BlockStatement):
        require(n.blockKind.name=='Sequential','parallel block')
        return statement(n.body,targets)
    if isinstance(n,ast.StatementList):
        fns = [statement(item,targets) for item in n.list]
        def run(get,updates):
            for fn in fns:
                fn(get,updates)
        return run
    if isinstance(n,ast.ExpressionStatement):
        e = n.expr
        require(isinstance(e,ast.AssignmentExpression) and e.isNonBlocking and
                not e.isCompound and e.timingControl is None,'unsupported assignment')
        dest = named(e.left)
        targets.add(dest)
        rhs = expression(e.right)
        return lambda get,updates:updates.__setitem__(dest,rhs(get))
    if isinstance(n,ast.ConditionalStatement):
        require(len(n.conditions)==1,'pattern')
        cond = expression(n.conditions[0].expr)
        a,b = statement(n.ifTrue,targets),statement(n.ifFalse,targets)
        return lambda get,updates:(a if cond(get) else b)(get,updates)
    if isinstance(n,ast.CaseStatement):
        require(n.condition.name=='Normal','wildcard')
        select = expression(n.expr)
        cases = {}
        for item in n.items:
            body = statement(item.stmt,targets)
            for tag in item.expressions:
                cases.setdefault(constant(tag),body)
        fallback = statement(n.defaultCase,targets)
        return lambda get,updates:cases.get(select(get),fallback)(get,updates)
    raise ValueError('unsupported statement')


class Machine:
    """Restricted combinational cone with simultaneous non-blocking writes."""
    def __init__(self,src,case):
        require(len(src.encode())<=16000 and not re.search(r'[`$]|\b(?:initial|generate|function|task)\b',src),
                'unsupported unit')
        compilation = ast.Compilation()
        compilation.addSyntaxTree(syntax.SyntaxTree.fromText(src))
        root = compilation.getRoot()
        require(len(root.topInstances)==1 and not any(d.isError() for d in compilation.getAllDiagnostics()),
                'unbound')
        top, = root.topInstances
        require(top.name==case['top'],'top changed')
        self.inputs = {p.name:p.hierarchicalPath for p in top.body.portList if p.direction.name=='In'}
        self.bits = [p.name for p in top.body.portList if p.direction.name=='In' and width(p)==1]
        self.observe = top.hierarchicalPath+'.'+case['observe']
        outputs = {p.hierarchicalPath:width(p) for p in top.body.portList if p.direction.name=='Out'}
        self.width = outputs[self.observe]
        self.wires,self.regs,self.writes = {},set(),[]
        clocks,aliases = set(),{}
        def connect(key,fn):
            require(key not in self.wires,'multiple drivers')
            self.wires[key] = fn
        def visit(node):
            if isinstance(node,ast.InstanceSymbol) and node.hierarchicalPath!=top.hierarchicalPath:
                for c in node.portConnections:
                    port,expr=c.port,c.expression
                    k = port.hierarchicalPath
                    if port.direction.name=='In':
                        connect(k,expression(expr))
                        if isinstance(expr,ast.NamedValueExpression):
                            aliases[k] = named(expr)
                    else:
                        require(port.direction.name=='Out' and isinstance(expr,ast.AssignmentExpression)
                                and width(expr.left)==width(port),'not simple output')
                        connect(named(expr.left),lambda get,k=k:get(k))
            elif isinstance(node,ast.NetSymbol) and node.initializer is not None:
                connect(node.hierarchicalPath,expression(node.initializer))
            elif isinstance(node,ast.ContinuousAssignSymbol):
                connect(named(node.assignment.left),expression(node.assignment.right))
            elif isinstance(node,ast.ProceduralBlockSymbol):
                body = node.body
                require(isinstance(body,ast.TimedStatement) and
                        isinstance(body.timing,ast.SignalEventControl) and
                        body.timing.edge.name=='PosEdge' and body.timing.iffCondition is None,'clock')
                clocks.add(named(body.timing.expr))
                targets = set()
                self.writes.append(statement(body.stmt,targets))
                require(not self.regs.intersection(targets),'multiple writers')
                self.regs.update(targets)
        top.visit(visit)
        for _ in range(len(aliases)):
            clocks = {aliases.get(c,c) for c in clocks}
        require(len(clocks)<=1 and clocks<=set(self.inputs.values()) and
                not self.regs.intersection(self.wires),'multiple domains')

    def step(self,inputs,state):
        memo = {k:inputs[name] for name,k in self.inputs.items()}
        memo.update(state)
        active = set()
        def get(k):
            if k not in memo:
                require(k not in active,'combinational cycle')
                active.add(k)
                memo[k] = self.wires[k](get)
                active.remove(k)
            return memo[k]
        updates = {}
        for fn in self.writes:
            fn(get,updates)
        if updates:
            state.update(updates)
            memo.clear()
            memo.update({k:inputs[name] for name,k in self.inputs.items()})
            memo.update(state)
        return get(self.observe)

    def predict(self,pins,init):
        state = dict.fromkeys(self.regs,0)
        if init is not None:
            self.step({k:int(k==init) for k in self.inputs},state)
        return [self.step(row,state) for row in pins]


UNSUPPORTED = (ValueError, IndexError, TypeError, KeyError, AttributeError, RuntimeError, OverflowError)


class Estimates:
    def __init__(self,folder,case,trace):
        self.case = case
        self.pins = trace['pins'][:48]
        self.width = trace['width']
        self.goal = case['expected'][:len(self.pins)]
        self.status = 'UNSUPPORTED'
        self.count = self.invalid = self.baselines = 0
        try:
            if case.get('headers') or sum((folder/f).stat().st_size for f in case['files'])>16000:
                return
            self.files = {f:(folder/f).read_text().splitlines() for f in case['files']}
            ref = self.build([])
            if (len(self.pins)<2 or ref.width!=self.width or trace['values'][:len(self.pins)]==self.goal
                    or any(set(row)!=set(ref.inputs) or None in row.values() for row in self.pins)):
                return
            self.status = 'UNMATCHED'
            for init in [None,'',*ref.bits[:8]]:
                self.baselines += 1
                if ref.predict(self.pins,init)==trace['values'][:len(self.pins)]:
                    self.init = init
                    self.status = 'MATCHED'
                    break
        except UNSUPPORTED:
            self.status = 'UNSUPPORTED'

    def build(self,rows):
        data = self.files.copy()
        for row in rows:
            e = row['edit']
            lines = data[e['file']].copy()
            require(lines[e['line']-1].strip()==e['before'],'unbound estimate')
            lines[e['line']-1] = e['after']
            data[e['file']] = lines
        return Machine('\n'.join('\n'.join(lines) for lines in data.values()),self.case)

    def score(self,rows):
        self.count += 1
        try:
            model = self.build(rows)
            require(model.width==self.width,'output width')
            return error_bits(model.predict(self.pins,self.init),self.goal,self.width)
        except UNSUPPORTED:
            self.invalid += 1
            return None
