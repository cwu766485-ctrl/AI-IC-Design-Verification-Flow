"""Infer a missing level-sensitive qualifier on an existing combinational transfer.

There is no lookup table synthesis. Only a single existing, varying Boolean signal
in the same module may qualify the original expression. A matched trace is a hint.
"""
from collections import defaultdict

from pyslang import ast

from tools.v14r5.brief import bind
from tools.v19.source import NAME, Source


def observed_outputs(dut,case,trace):
    ports={p.name:p.type.bitWidth for p in dut.body.portList
           if p.direction.name=='Out' and p.type.isIntegral}
    names=case.get('outputs',[case['observe']])
    if not all(n in ports for n in names) or sum(ports[n] for n in names)!=trace['width']:
        return {}
    # Only use a packed field if the public output probe confirms its interpretation.
    fields={}
    for order in (names,list(reversed(names))):
        pos=0
        candidate={}
        for name in order:
            w=ports[name]
            mask=(1<<w)-1
            actual=[(x>>pos)&mask for x in trace['values']]
            if len(order)>1 and actual!=[r.get(name) for r in trace['probes']]:
                break
            candidate[name]=(w,actual,[(x>>pos)&mask for x in case['expected']])
            pos+=w
        else:
            if fields and candidate!=fields:
                return {}
            fields=candidate
    return fields


def proposals(folder,case,trace):
    if len(trace['values'])<8 or 'probes' not in trace:
        return []
    driver,comp,dut=bind(folder.resolve(),case)
    src=Source(folder,case,driver)
    fields=observed_outputs(dut,case,trace)
    if not fields:
        return []
    writes=defaultdict(list)
    clocks=set()
    def collect(n):
        if isinstance(n,ast.InstanceSymbol):
            return ast.VisitAction.Skip
        if isinstance(n,ast.SignalEventControl):
            clocks.add(src.text(n.expr))
        if isinstance(n,ast.ContinuousAssignSymbol):
            a=n.assignment
            if isinstance(a.left,ast.NamedValueExpression):
                writes[a.left.symbol.name].append(a.right)
        if isinstance(n,ast.NetSymbol) and n.initializer is not None:
            writes[n.name].append(n.initializer)
    dut.body.visit(collect)
    controls=[p.name for p in dut.body.portList if p.direction.name=='In' and
              p.type.isIntegral and p.type.bitWidth==1 and NAME.fullmatch(p.name) and p.name not in clocks]
    jointly=defaultdict(list)
    for name,(width,actual,expected) in fields.items():
        if actual==expected or len(writes[name])!=1 or len(set(expected))<2:
            continue
        expr,=writes[name]
        raw=src.text(expr)
        if not raw or len(raw)>160:
            continue
        for ctrl in controls[:32]:
            vals=[p.get(ctrl) for p in trace['pins']]
            if len(vals)!=len(actual) or set(vals)!={0,1} or min(vals.count(0),vals.count(1))<2:
                continue
            for flag in (0,1):
                active=[bool(v^flag) for v in vals]
                if sum(a!=0 and enabled for a,enabled in zip(actual,active))<2:
                    continue
                pred=[a if enabled else 0 for a,enabled in zip(actual,active)]
                if pred==expected and sum(x!=y for x,y in zip(actual,pred))>=2:
                    gate=('!' if flag else '')+ctrl
                    jointly[gate].append((expr,f"({gate} ? ({raw}) : '0)"))
    for edits in jointly.values():
        if len(edits)>1:
            src.emit('block-qualify',edits)
        for edit in edits:
            src.emit('block-qualify',[edit])
    return list(src.proposals.values())
