"""Syntax-directed, name-independent temporary interventions. No project dictionary."""
from bisect import bisect_right
from collections import defaultdict
import re

from pyslang import syntax

OPS = {'==':['!='], '!=':['=='], '<':['<=','>'], '>':['>=','<'], '>=':['>','<='],
       '<=':['<','>='], '+':['-'], '-':['+'], '>>':['<<'], '<<':['>>'],
       '&&':['||'], '||':['&&'], '&':['|','^'], '|':['&','^'], '^':['|','&'],
       '^~':['^'], '~^':['^']}


def variants(text, spans, limit):
    """Round-robin over candidates, with stable syntax order inside one priority.

    Work in UTF-8 byte offsets, as used by slang. Never edit headers or LHSs.
    """
    data = text.encode()
    tree = syntax.SyntaxTree.fromText(text)
    offset = [i for i,c in enumerate(data) if c==10]
    def line(i):
        return bisect_right(offset,i)+1

    mapping = defaultdict(list)
    for key in spans:
        for y in range(key[1], key[2]+1):
            mapping[y].append(key)
    queues = defaultdict(list)
    seen = set()

    def propose(start,end,new,kind,priority):
        if end <= start or not (0 <= start < end <= len(data)):
            return
        before = data[start:end].decode()
        y = line(start)
        if before == new or '\n' in before+new or not mapping.get(y) or len(before)>256:
            return
        # Assign a local probe only to the most precise covered source span.
        key = min(mapping[y],key=lambda k:(k[2]-k[1],k[1]))
        signature = (start,end,new)
        if signature not in seen:
            seen.add(signature)
            queues[key].append((priority,dict(span=key, line=y, start=start, end=end,
                                              before=before, after=new, kind=kind)))

    def bounds(node):
        sr = node.sourceRange
        return sr.start.offset, sr.end.offset

    def expression(n):
        if not isinstance(n,syntax.SyntaxNode):
            return
        a,b = bounds(n)
        s = data[a:b].decode()
        kind = n.kind.name
        if isinstance(n,syntax.BinaryExpressionSyntax):
            token = n.operatorToken
            orig = token.rawText
            loc = token.location.offset
            if data[loc:loc+len(orig)] == orig.encode():
                for op in OPS.get(orig,()):
                    propose(loc,loc+len(orig),op,'operator',0)
        elif kind in ('UnaryLogicalNotExpression','UnaryBitwiseNotExpression') and s[:1] in ('!', '~'):
            propose(a,a+1,'','remove_inversion',0)
        elif kind in ('IntegerLiteralExpression','IntegerVectorExpression'):
            m = re.fullmatch(r"(?:(\d+)'([bBdDhHoO]))?([0-9a-fA-F_]+)", s)
            if m and len(s)<48:
                width = int(m[1] or 32)
                radix = {'b':2,'d':10,'h':16,'o':8}[(m[2] or 'd').lower()]
                value = int(m[3].replace('_',''),radix)
                for alt in (value ^ 1,value-1,value+1):
                    if 0 < width <= 128 and 0 <= alt < (1<<width):
                        propose(a,b,(str(width)+"'d" if m[1] else '')+str(alt),'literal',1)
        elif kind == 'ConditionalExpression':
            for branch in (n.left,n.right):
                x,y = bounds(branch)
                propose(a,b,'('+data[x:y].decode()+')','branch',3)

    def visit(n):
        if not isinstance(n,syntax.SyntaxNode):
            return
        kind = n.kind.name
        if kind in ('AssignmentExpression','NonblockingAssignmentExpression'):
            if n.parent.kind.name not in ('ContinuousAssign','ExpressionStatement'):
                return
            part = n.right
        elif kind == 'ConditionalPredicate' and n.parent.kind.name in (
                'ConditionalStatement','ConditionalExpression'):
            part = n
        elif (kind == 'EqualsValueClause' and n.parent.parent is not None
              and n.parent.parent.kind.name=='NetDeclaration'):
            part = n.expr
        else:
            return
        a,b = bounds(part)
        body = data[a:b].decode()
        if not any(i in mapping for i in range(line(a),line(b)+1)):
            return
        part.visit(expression)
        guard = kind=='ConditionalPredicate'
        if not body.strip() or body.lstrip().startswith('`'):
            return
        propose(a,b,('!' if guard else '~')+'('+body+')','guard' if guard else 'invert',2)
        for value in ("'0","'1"):
            propose(a,b,value,'clamp',4)

    tree.root.visit(visit)
    ordered = [sorted(queues[k],key=lambda z:z[0]) for k in spans if queues[k]]
    result = []
    for i in range(max(map(len,ordered),default=0)):
        for q in ordered:
            if i<len(q):
                result.append(q[i][1])
                if len(result)==limit:
                    return result
    return result


def apply(text, edit):
    raw = text.encode()
    a,b = edit['start'],edit['end']
    if not 0 <= a < b <= len(raw) or raw[a:b] != edit['before'].encode():
        raise ValueError('edit mismatch')
    return (raw[:a]+edit['after'].encode()+raw[b:]).decode()
