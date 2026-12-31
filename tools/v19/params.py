"""Structural repair of direct module parameter bindings. No simulation or oracle access."""
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
import re

from pyslang import SVInt, ast, parsing, syntax

from tools.v14r5.brief import bind
from tools.v14r5.packet import sources
from tools.v161.repair import _UNSUPPORTED

LIMIT = 160
NAME = re.compile(r'[A-Za-z_]\w*', re.ASCII)


def _number(p):
    if isinstance(p, ast.ParameterSymbol) and NAME.fullmatch(p.name) and p.type.isIntegral:
        x = p.value.value
        if isinstance(x, SVInt) and not x.hasUnknown and 0 < p.type.bitWidth <= 4096:
            return int(x)


def _visible(scope, symbol):
    resolved = scope.lookupName(symbol.name)
    return resolved is not None and resolved==symbol


def _actual(conn):
    x = conn.expression
    if isinstance(x, ast.AssignmentExpression):
        x = x.left
    while isinstance(x, ast.ConversionExpression) and x.isImplicit:
        x = x.operand
    if isinstance(x, ast.NamedValueExpression) and isinstance(x.symbol, (ast.NetSymbol, ast.VariableSymbol)):
        return x.symbol


def _shape(symbol, parameters):
    """Identify a single parameter in a packed range. Compare tokens modulo alpha-renaming."""
    if not symbol or not symbol.declaredType or not symbol.type.isPackedArray:
        return None
    spec = symbol.declaredType.typeSyntax
    if not spec:
        return None
    tokens = []
    spec.visit(lambda n: tokens.append(n.rawText) if isinstance(n, parsing.Token) and n.rawText else None)
    if '[' not in tokens or ']' not in tokens:
        return None
    tokens = tokens[tokens.index('['):]
    names = {t for t in tokens if t in parameters}
    if len(names)==1:
        name, = names
        return name, tuple('@' if t==name else t for t in tokens)


def _evidence(child, parent, formals):
    """Only plain packed connections are used as width evidence."""
    support = Counter()
    widths = set()
    for c in child.portConnections:
        if not isinstance(c.port, ast.PortSymbol):
            continue
        formal = _shape(c.port.internalSymbol, formals)
        if not formal:
            continue
        f, pattern = formal
        widths.add(f)
        actual = _actual(c)
        if (not actual or not actual.type.isIntegral or not NAME.fullmatch(actual.name)
                or (actual.parentScope!=child.parentScope and
                    actual.parentScope!=child.parentScope.containingInstance)
                or not _visible(child.parentScope, actual)):
            continue
        if actual.type.bitWidth==c.port.type.bitWidth:
            continue
        shape = _shape(actual, parent)
        if shape and shape[1]==pattern:
            support[f,shape[0]] += 1
        elif (pattern in (('[','@','-','1',':','0',']'), ('[','0',':','@','-','1',']'))
              and actual.isDeclaredBefore(child) is True):
            support[f,'$bits('+actual.name+')'] += 1
    # Multiple equivalent packed ports would otherwise yield several indistinguishable
    # $bits expressions. Prefer an explicit shape relation, then the first bound port.
    for f in widths:
        keys = [k for k in support if k[0]==f]
        inferred = [k for k in keys if k[1].startswith('$bits(')]
        keep = 1 if len(inferred)==len(keys) else 0
        for k in inferred[keep:]:
            del support[k]
    return support, widths


def _render(raw, manager, changes):
    """Byte-bound replacements, coalescing edits that share a physical line."""
    grouped = defaultdict(list)
    for token, value in changes:
        if isinstance(token, parsing.Token):
            span, old = token.range, token.rawText
        else:
            span, old = token.sourceRange, str(token).strip()
        a,b = span.start, span.end
        if (not old or not manager.isFileLoc(a) or not manager.isFileLoc(b) or
                a.buffer!=b.buffer or any(t in old for t in ('\r','\n','/*','//','`'))):
            return
        file = Path(str(manager.getFullPath(a.buffer))).resolve()
        if file not in raw:
            return
        data = raw[file]
        i,j = a.offset,b.offset
        line = manager.getLineNumber(a)
        if data[i:j]!=old.encode() or line!=data.count(b'\n',0,i)+1:
            return
        lo = data.rfind(b'\n',0,i)+1
        hi = data.find(b'\n',j)
        hi = len(data) if hi<0 else hi
        grouped[file,line,lo,hi].append((i,j,value.encode()))
    edits = []
    for (file,line,lo,hi), changes in sorted(grouped.items()):
        data = raw[file][lo:hi]
        before = data.decode().strip()
        end = hi
        for i,j,value in sorted(changes,reverse=True):
            if j>end:
                return
            data = data[:i-lo]+value+data[j-lo:]
            end = i
        after = data.decode().strip()
        if before==after or len(after)>4096 or _UNSUPPORTED.search(after):
            return
        edits.append(dict(file=file.name,line=line,before=before,after=after))
    return edits


def _simple_header(stmt, child, raw, manager):
    if not isinstance(stmt,syntax.HierarchyInstantiationSyntax) or len(stmt.instances)!=1:
        return False
    start = stmt.type.location
    end = child.syntax.getFirstToken().location
    if not (manager.isFileLoc(start) and manager.isFileLoc(end) and start.buffer==end.buffer):
        return False
    source = Path(str(manager.getFullPath(start.buffer))).resolve()
    if source not in raw or not 0<end.offset-start.offset<=16384:
        return False
    header = raw[source][start.offset:end.offset]
    return b'`' not in header and NAME.fullmatch(stmt.type.rawText)


def _alternatives(child, parent, stmt):
    ports = [p for p in child.body.parameters if not p.isLocalParam]
    if not ports or len(ports)>64 or any(not isinstance(p,ast.ParameterSymbol) for p in ports):
        return
    formals = {p.name:p for p in ports if _number(p) is not None}
    if not formals:
        return
    pv = stmt.parameters
    args = [n for n in pv.parameters if not isinstance(n,parsing.Token)] if pv else []
    ordered = bool(args and isinstance(args[0],syntax.OrderedParamAssignmentSyntax))
    if ordered:
        if (len(args)>len(ports) or
                any(not isinstance(n,syntax.OrderedParamAssignmentSyntax) for n in args)):
            return
        assigned = {p.name:n for p,n in zip(ports,args)}
    else:
        if any(not isinstance(n,syntax.NamedParamAssignmentSyntax) for n in args):
            return
        assigned = {n.name.valueText:n for n in args}
    support, widths = _evidence(child,parent,formals)
    used, direct = set(), {}
    for name,a in assigned.items():
        if name not in formals or a.expr is None:
            continue
        expr = formals[name].initializer
        if expr is None:
            continue
        def read(n):
            if isinstance(n,ast.NamedValueExpression) and n.symbol.name in parent and parent[n.symbol.name]==n.symbol:
                used.add(n.symbol.name)
        expr.visit(read)
        while isinstance(expr,ast.ConversionExpression) and expr.isImplicit:
            expr = expr.operand
        if (isinstance(expr,ast.NamedValueExpression) and expr.symbol.name in parent
                and parent[expr.symbol.name]==expr.symbol
                and str(a.expr).strip()==expr.symbol.name):
            direct[name] = expr.symbol.name

    def rewrite(changes):
        result, extra = [], []
        for f,value in changes:
            node = assigned.get(f)
            if node is None:
                if formals[f].isOverridden:
                    return
                if ordered:
                    index = len(args) + len(extra)
                    if index>=len(ports) or ports[index].name!=f:
                        return
                    extra.append(value)
                else:
                    extra.append(f'.{f}({value})')
            elif node.expr is None:
                result.append((node.closeParen,value+')'))
            else:
                result.append((node.expr,value))
        if extra:
            contents = ', '.join(extra)
            if pv:
                result.append((pv.closeParen,(', ' if args else '')+contents+')'))
            else:
                result.append((stmt.type,stmt.type.rawText+' #('+contents+')'))
        return result

    # Require unambiguous shape correspondences for an atomic multi-binding repair.
    mapping = []
    for f in formals:
        targets = [x for name,x in support if name==f]
        if len(targets)==1 and direct.get(f)!=targets[0]:
            mapping.append((f,targets[0]))
    swaps = set()
    for a,b in combinations(direct,2):
        x,y = direct[a],direct[b]
        if ((a in widths and not support[a,y]) or (b in widths and not support[b,x])
                or x==y or _number(parent[x])==_number(parent[y])):
            continue
        changes = [(a,y),(b,x)]
        swaps.add(frozenset(changes))
        evidence = support[a,y]+support[b,x]
        yield (0 if evidence else 3, -evidence), 'swap', rewrite(changes)
    if 2<=len(mapping)<=4 and frozenset(mapping) not in swaps:
        yield (0,-len(mapping)), 'bundle', rewrite(mapping)

    for f,p in formals.items():
        missing = f not in assigned or assigned[f].expr is None
        for value in dict.fromkeys([x for name,x in support if name==f]+list(parent)):
            evidence = support[f,value]
            if (f in widths and not evidence) or value==direct.get(f):
                continue
            if value in parent and _number(parent[value])==_number(p):
                continue
            if evidence:
                tier = 1
            elif (value not in used and missing and not parent[value].isLocalParam):
                tier = 2
            elif not missing and value not in used and not parent[value].isLocalParam:
                tier = 4
            else:
                tier = 5
            yield (tier,-evidence), ('forward' if missing else 'rebind'),rewrite([(f,value)])


def proposals(folder: Path, case: dict) -> list[dict]:
    root = folder.resolve()
    driver, comp, dut = bind(root,case)
    raw = {root/f:(root/f).read_bytes() for f in sources(case)}
    ranked, seen = [], set()

    def visit(child):
        if isinstance(child,ast.GenerateBlockSymbol) and child.isUninstantiated:
            return ast.VisitAction.Skip
        if not isinstance(child,ast.InstanceSymbol) or child==dut or not child.isModule:
            return
        body = child.parentScope.containingInstance
        if not isinstance(body,ast.InstanceBodySymbol) or not child.syntax or child.arrayPath:
            return
        stmt = child.syntax.parent
        if not _simple_header(stmt,child,raw,driver.sourceManager):
            return
        site = stmt.type.location
        if site in seen or len(seen)>=256 or len(ranked)>=8*LIMIT:
            return
        seen.add(site)
        parent = {p.name:p for p in body.parameters[:64] if _number(p) is not None
                  and p.isDeclaredBefore(child) is True and _visible(child.parentScope, p)}
        for rank,kind,changes in _alternatives(child,parent,stmt):
            if changes and (edits:=_render(raw,driver.sourceManager,changes)):
                ranked.append((rank,dict(kind='param-'+kind,edits=edits)))
            if len(ranked)>=8*LIMIT:
                break

    dut.visit(visit)
    unique = {}
    for _,row in sorted(ranked,key=lambda pair:pair[0]):
        key = tuple((e['file'],e['line'],e['after']) for e in row['edits'])
        unique.setdefault(key,row)
        if len(unique)==LIMIT:
            break
    return list(unique.values())
