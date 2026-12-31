"""Generate complete, bounded RTL statement transactions from elaborated hardware."""

from pyslang import ast
from tools.v14r5.brief import bind
from tools.v18.generate import unwrap
from tools.v18.routing import _integer, _net, SELECT
from tools.v19.source import NAME, Source


def children(node, cls, limit=96):
    found=[]
    def visit(n):
        if len(found)>=limit:
            return ast.VisitAction.Skip
        if isinstance(n,cls):
            found.append(n)
    node.visit(visit)
    return found


def writes(stmt):
    """Direct assignments only. Do not combine unrelated nested predicates."""
    if isinstance(stmt,ast.BlockStatement):
        stmt=stmt.body
    seq=stmt.list if isinstance(stmt,ast.StatementList) else [stmt]
    return [s.expr for s in seq if isinstance(s,ast.ExpressionStatement)
            and isinstance(s.expr,ast.AssignmentExpression) and not s.expr.isCompound]


def align(src, stmt):
    # A one-hot or contiguous low mask shifted by a selector determines the unit.
    # Use the mask geometry to steer read slices, their sign bit and store offsets.
    assigns=writes(stmt)
    shifts=[unwrap(a.right) for a in assigns if isinstance(unwrap(a.right),ast.BinaryExpression)
            and unwrap(a.right).op.name=='LogicalShiftLeft']
    masks=[s for s in shifts if _integer(s.left) is not None and _integer(s.left)>0
           and _integer(s.left)&(_integer(s.left)+1)==0 and s.right.constant is None]
    if len(masks)!=1:
        return [],[]
    mask,=masks
    select=src.text(mask.right)
    slots=mask.type.bitWidth
    active=_integer(mask.left).bit_length()
    if not (select and 1<=active<slots<=128 and len(select)<128):
        return [],[]
    lanes,stores=[],[]
    for op in shifts:
        if _integer(op.left) is None and op.type.bitWidth>slots and op.type.bitWidth%slots==0:
            stores.append((op.right,f'(({select}) * {op.type.bitWidth//slots})'))
    for a in assigns:
        parts=children(a.right,SELECT)
        for part in parts:
            sym=_net(part)
            if not (isinstance(part,ast.RangeSelectExpression) and sym and
                    part.selectionKind==ast.RangeSelectionKind.Simple and
                    _integer(part.right)==0 and sym.type.isPackedArray and
                    sym.type.fixedRange.right==0 and sym.type.fixedRange.left>0 and
                    sym.type.bitWidth%slots==0 and NAME.fullmatch(sym.name)):
                continue
            unit=sym.type.bitWidth//slots
            width=unit*active
            if part.type.bitWidth!=width or _integer(part.left)!=width-1:
                continue
            off=f'(({select}) * {unit})'
            lanes.append((part,f'{sym.name}[{off} +: {width}]'))
            for bit in parts:
                if (isinstance(bit,ast.ElementSelectExpression) and _net(bit) is not None
                        and _net(bit).hierarchicalPath==sym.hierarchicalPath
                        and _integer(bit.selector)==width-1):
                    lanes.append((bit,f'{sym.name}[{off} + {width-1}]'))
    return lanes,stores


def name_of(left):
    return left.symbol.hierarchicalPath if isinstance(left,ast.NamedValueExpression) else None


def balance(src, cond):
    """Fill missing assignments in a constant reset branch or align branch priorities."""
    if cond.ifFalse is None or len(cond.conditions)!=1:
        return
    a,b=cond.ifTrue,cond.ifFalse
    for reset,normal in ((a,b),(b,a)):
        initial=writes(reset)
        if not initial or not all(w.isNonBlocking and _integer(w.right) is not None for w in initial):
            continue
        assigned={name_of(w.left) for w in initial}
        missing={}
        for w in children(normal,ast.AssignmentExpression):
            key=name_of(w.left)
            if (key and key not in assigned and w.isNonBlocking and w.left.type.isIntegral
                    and NAME.fullmatch(src.text(w.left))):
                missing[key]=src.text(w.left)
        if not 1<=len(missing)<=6:
            continue
        additions=' '.join(f"{name} <= '0;" for name in missing.values())
        if isinstance(reset,ast.BlockStatement) and reset.syntax:
            first=reset.syntax.getFirstToken()
            if first.rawText=='begin' and not getattr(reset.syntax,'beginName',None):
                src.emit('block-reset',[(first,'begin '+additions)])
        elif isinstance(reset,ast.ExpressionStatement) and src.text(reset):
            src.emit('block-reset',[(reset,'begin '+src.text(reset)+' '+additions+' end')])
    # A single branch assignment that omitted the other branch's two-way transfer.
    x,y=writes(a),writes(b)
    if not x or not y:
        return
    swaps=[]
    for left in x:
        same=[right for right in y if name_of(right.left)==name_of(left.left)]
        if len(same)!=1 or not name_of(left.left):
            continue
        right=same[0]
        u,v=src.text(left.right),src.text(right.right)
        if (u and v and u!=v and left.isNonBlocking==right.isNonBlocking and
                not (_integer(left.right) is not None and _integer(right.right) is None)):
            swaps.extend([(left.right,v),(right.right,u)])
    if len(swaps)>=4:
        src.emit('block-branch-transfer',swaps)


def priority(src, block):
    # Two sequential ifs assigning the same state: make the first update exclusive.
    body=block.body
    if not isinstance(body,ast.StatementList):
        return
    seq=list(body.list)
    for prev,cur in zip(seq,seq[1:]):
        if not (isinstance(prev,ast.ConditionalStatement) and prev.ifFalse is None
                and isinstance(cur,ast.ConditionalStatement) and cur.syntax):
            continue
        a,b=writes(prev.ifTrue),writes(cur.ifTrue)
        if not a or not b or not all(w.isNonBlocking and name_of(w.left) for w in a+b):
            continue
        if {name_of(w.left) for w in a}!={name_of(w.left) for w in b}:
            continue
        tok=cur.syntax.getFirstToken()
        if tok.rawText=='if':
            src.emit('block-priority',[(tok,'else if')])


def arithmetic(src, node):
    """Propagate signedness to both sides of arithmetic, shift and comparisons."""
    op=node.op.name
    if op not in ('LessThan','LessThanEqual','GreaterThan','GreaterThanEqual',
                  'Multiply','Divide','Mod','LogicalShiftRight','ArithmeticShiftRight'):
        return
    if not hasattr(node.syntax,'operatorToken'):
        return
    shift=op in ('LogicalShiftRight','ArithmeticShiftRight')
    operands=[unwrap(node.left)] if shift else [unwrap(node.left),unwrap(node.right)]
    if not all(n.type.isIntegral and src.text(n) and n.type.bitWidth>=2 for n in operands):
        return
    signed=not all(n.type.isSigned for n in operands)
    if op=='LogicalShiftRight':
        signed=True
    fn='$signed' if signed else '$unsigned'
    edits=[(n,f'{fn}({src.text(n)})') for n in operands]
    if shift:
        edits.append((node.syntax.operatorToken,'>>>' if signed else '>>'))
    src.emit('block-sign',edits)


def proposals(folder,case):
    driver,comp,dut=bind(folder.resolve(),case)
    src=Source(folder,case,driver)
    control,ops,blocks=[],[],[]
    def visit(n):
        if isinstance(n,ast.GenerateBlockSymbol) and n.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(n,ast.SignalEventControl):
            return ast.VisitAction.Skip
        if isinstance(n,ast.CaseStatement):
            parts=[align(src,item.stmt) for item in n.items[:64]]
            reads=[x for a,_ in parts for x in a]
            stores=[x for _,b in parts for x in b]
            if reads or stores:
                src.emit('block-lane-map',reads+stores)
                src.emit('block-lane-read',reads)
                src.emit('block-lane-write',stores)
        elif isinstance(n,ast.BlockStatement):
            blocks.append(n)
        elif isinstance(n,ast.ConditionalStatement):
            control.append(n)
        elif isinstance(n,ast.BinaryExpression):
            ops.append(n)
    dut.body.visit(visit)
    for block in blocks:
        priority(src,block)
        reads,stores=align(src,block)
        src.emit('block-lane-local',reads+stores)
    for n in control:
        balance(src,n)
    for n in ops:
        arithmetic(src,n)
    return list(src.proposals.values())
