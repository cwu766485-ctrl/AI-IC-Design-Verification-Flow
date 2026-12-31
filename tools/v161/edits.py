"""Bounded one-token repair proposals. Never read a fix, task label or extra bench."""
from collections import defaultdict
from pathlib import Path
import re

from pyslang import ast

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import require
from tools.v14r5.brief import bind
from tools.v14r5.packet import packet, sources
from tools.v16.active import weights
from tools.v16.policy import options, prediction
from tools.v16.trace_graph import graph_trace

CAP = 24
STRATEGIES = ('encounter', 'structure', 'guided')
OPS = {'+':['-'], '-':['+'], '<<':['>>'], '>>':['<<'], '&&':['||'], '||':['&&'],
       '&':['|','^'], '|':['&','^'], '^':['|','&'], '==':['!='], '!=':['=='],
       '<':['<=','>','>='], '>':['>=','<','<='], '<=':['<','>=','>'], '>=':['>','<=','<']}
NUMBER = re.compile(r"(?:(\d+)'([bBdDhH]))?([0-9a-fA-F]+)")


def constants(raw):
    match = NUMBER.fullmatch(raw)
    if not match:
        return
    width, base, digits = match.groups()
    base = (base or 'd').lower()
    radix = {'b':2, 'h':16, 'd':10}[base]
    if len(digits)>64 or (width and not 1<=int(width)<=64):
        return
    n = int(digits, radix)
    for v in (n-1, n+1):
        if 0<=v<1<<int(width or 31):
            yield raw[:-len(digits)] + format(v,'x' if base=='h' else base)


def alternatives(folder, case):
    """Inspect real syntax tokens under the DUT, not comments, macros or the checker."""
    folder = folder.resolve()
    driver, compilation, dut = bind(folder, case)
    manager = driver.sourceManager
    content = {folder/name:(folder/name).read_bytes() for name in sources(case)}
    edits = {}
    def add(loc, old, new, kind):
        if not old or not manager.isFileLoc(loc):
            return
        path = Path(str(manager.getFullPath(loc.buffer))).resolve()
        if path not in content:
            return
        raw = content[path]
        i = loc.offset
        if raw[i:i+len(old)] != old.encode() or '\n' in old:
            return
        lo, hi = raw.rfind(b'\n',0,i)+1,raw.find(b'\n',i)
        hi = len(raw) if hi<0 else hi
        if hi-lo>4096:
            return
        before = raw[lo:hi].decode().strip()
        if not before or '`' in before:
            return
        after = (raw[lo:i]+new.encode()+raw[i+len(old):hi]).decode().strip()
        line = manager.getLineNumber(loc)
        if before==after or line!=raw.count(b'\n',0,i)+1:
            return
        key = (path.name,line,after)
        edits.setdefault(key,dict(kind=kind,edit=dict(file=path.name,line=line,
                                                     before=before,after=after)))
    def visit(node):
        if isinstance(node,ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(node,ast.BinaryExpression) and hasattr(node.syntax,'operatorToken'):
            token = node.syntax.operatorToken
            for replacement in OPS.get(token.rawText,()):
                add(token.location,token.rawText,replacement,'operator')
        elif isinstance(node,ast.UnaryExpression) and hasattr(node.syntax,'operatorToken'):
            token = node.syntax.operatorToken
            if token.rawText in ('!','~'):
                add(token.location,token.rawText,'','polarity')
        elif isinstance(node,ast.IntegerLiteral) and node.syntax:
            token = str(node.syntax).strip()
            for replacement in constants(token):
                add(node.sourceRange.start,token,replacement,'boundary')
        elif isinstance(node,(ast.ConditionalStatement,ast.ConditionalExpression)):
            for cond in node.conditions:
                expr=cond.expr
                if isinstance(expr,ast.NamedValueExpression):
                    token=str(expr.syntax).strip()
                    if re.fullmatch(r'[A-Za-z_]\w*',token):
                        add(expr.sourceRange.start,token,'!'+token,'polarity')
    dut.visit(visit)
    return list(edits.values())


def portfolios(folder, trace):
    """Treat an unobserved target as unknown. Static dependency depth always precedes ML."""
    seal = packet(folder)
    require(trace['inputs']==seal,'wrong input')
    case = read(folder/'case.json')
    if trace['values']==case['expected']:
        return [],{k:[] for k in STRATEGIES}
    model = weights()
    scores = defaultdict(float)
    for action in options(case,graph_trace(folder,case,trace)):
        scores[action.signal] = max(scores[action.signal],prediction(model,action.features))
    sites = defaultdict(list)
    for edge in trace['dependencies']:
        file,lo,hi = edge['span']
        uncertain,depth,control = edge['priority']
        for line in range(lo,hi+1):
            sites[file,line].append((uncertain,depth,control,-scores[edge['target']]))
    pool = alternatives(folder,case)
    for row in pool:
        edit = row['edit']
        row['priority'] = min(sites[edit['file'],edit['line']],default=(2,0,0,0))
    rank = {}
    for strategy,n in zip(STRATEGIES,(0,3,4),strict=True):
        # Prioritize the first change at each site before alternative edits at that site.
        counts = defaultdict(int)
        keys = []
        for j,row in enumerate(pool):
            e = row['edit']
            site = (e['file'],e['line'])
            keys.append((row['priority'][0]==2,counts[site],*row['priority'][:n]) if n else (j,))
            counts[site]+=1
        rank[strategy] = sorted(range(len(pool)),key=keys.__getitem__)[:CAP]
    require(packet(folder)==seal,'input drift')
    return pool,rank
