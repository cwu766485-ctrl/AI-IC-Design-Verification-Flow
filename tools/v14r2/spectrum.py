"""Public, name-independent, sampled evidence for a single checked output.

A path describes a structural possibility. A matching guard is not a proof of
execution, and the checker is never used to infer expected internal signals.
"""
from collections import defaultdict
from itertools import groupby
import json
import re

from runtime.evidence.evidence_store import EvidenceStore
from runtime.hardware.graph_store import fixed_interval
from runtime.localization.temporal_slice import TemporalSlicer
from runtime.waveform.vcd_reader import read_vcd
from tools.v13.drivers import drivers
from tools.v13.portfolio import elaborate


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=True,
                      allow_nan=False).encode()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate(case, limits):
    require(isinstance(case,dict) and set(case)=={'top','scope','observe','scenarios'}, 'manifest')
    for k in ('top','scope','observe'):
        parts = case[k].split('.') if k=='scope' else [case[k]]
        require(all(re.fullmatch(r'[A-Za-z_]\w*',part) for part in parts), 'identifier')
    scenarios = case['scenarios']
    require(isinstance(scenarios,list) and 0<len(scenarios)<=limits['scenarios'], 'scenario count')
    previous, total = -1, 0
    for row in scenarios:
        require(set(row) in ({'failed','samples'},{'failed','samples','mismatch_bits'})
                and type(row['failed']) is bool, 'outcome')
        require(isinstance(row['samples'],list) and row['samples'], 'empty samples')
        for tick in row['samples']:
            require(type(tick) is int and tick>previous, 'sample order')
            previous = tick
            total += 1
        if 'mismatch_bits' in row:
            bits = row['mismatch_bits']
            require(isinstance(bits,list) and all(type(b) is int and b>=0 for b in bits)
                    and len(bits)==len(set(bits)) and bool(bits)==row['failed'], 'bit mismatch')
    require(total<=limits['total_samples'], 'sample limit')


def known(value):
    return bool(value) and set(value)<=set('01')


def assignments(graph, proof):
    return [graph.constructs[i] for kind,i,*_ in proof['path'] if kind=='write']


class Observations:
    def __init__(self, graph, wave, case, limits):
        self.graph, self.wave = graph, wave
        self.alias = {n:case['scope']+n[len(case['top']):] for n in graph.nodes
                      if n.startswith(case['top']+'.')}
        self.slicer = TemporalSlicer(graph,wave,aliases=self.alias)
        self.times = [[t*wave.timescale_fs for t in r['samples']] for r in case['scenarios']]
        self.output = case['top']+'.'+case['observe']
        self.width = graph.nodes[self.output]['width']
        signal = wave.signals.get(self.alias[self.output])
        require(signal and signal.width==self.width,'unbound output')
        require(self.times[-1][-1]<=wave.end_fs, 'capture ended early')
        require(all(known(self.slicer.value(self.output,None,t[-1],True)) for t in self.times),
                'unknown endpoint')
        require(all(b<self.width for r in case['scenarios'] for b in r.get('mismatch_bits',[])),
                'bit out of bounds')
        self.writers = defaultdict(list)
        for a in graph.constructs:
            if a['kind']=='ASSIGNMENT':
                for name, select in a['target_accesses']:
                    self.writers[name].append((a,select))
        self.memo, self.probes = {}, 0
        self.limit = limits['max_guard_probes']
        self.domain = set()
        self.unsafe = False
        self.clocks = {}

    def clock(self, trigger):
        # A second edge trigger may be an async reset. Accept only a uniquely
        # sampled posedge and other triggers provably quiescent in each window.
        name = self.alias.get(trigger['signal'])
        edge = trigger['edge']
        if name not in self.wave.signals or edge not in ('PosEdge','NegEdge'):
            return 'UNKNOWN'
        if (name,edge) not in self.clocks:
            inactive = '0' if edge=='PosEdge' else '1'
            primary, stable = edge=='PosEdge', True
            for ts in self.times:
                changes = self.wave.transitions(name,ts[0],ts[-1])
                start = self.wave.value(name,ts[0],before=True)
                stable &= start==inactive and not changes
                primary &= (start=='0' and all(v in ('0','1') for _,v in changes)
                            and [t for t,v in changes if v=='1']==ts)
            self.clocks[name,edge] = 'MAIN' if primary else 'STABLE' if stable else 'UNKNOWN'
        return self.clocks[name,edge]

    def active(self, a, time):
        key = (a['id'],time)
        if key in self.memo:
            return self.memo[key]
        self.probes += 1
        require(self.probes<=self.limit, 'guard work limit')
        if a['sequential']:
            clocks = a.get('clocks',())
            modes = [self.clock(c) for c in clocks]
            if modes.count('MAIN')!=1 or 'UNKNOWN' in modes:
                self.unsafe = True
                return None
            clk = self.alias[clocks[modes.index('MAIN')]['signal']]
            self.domain.add(self.wave.signals[clk].code)
        # A case mismatch on missing/X bits must not make default appear proven.
        for g in a['guards']:
            if g['polarity'] is None or not g['expression'] or any(
                    not known(self.slicer.value(s,b,time,True)) for s,b in g['reads']):
                self.memo[key] = None
                return None
        self.memo[key] = self.slicer.assignment_active(a,time,before=True)
        return self.memo[key]

    def reaches(self, chain, timeline):
        """Walk back from the public sample. Stop at independent reset boundaries."""
        pos = len(timeline)-1
        for a in chain:
            if len(a['target_accesses'])!=1:
                return None
            target, select = a['target_accesses'][0]
            if select and fixed_interval(select) is None:
                return None
            if self.graph.nodes[target]['kind']=='MEMORY':
                return None
            if not a['sequential']:
                fired = self.active(a,timeline[pos])
                if fired is not True:
                    return fired
                continue
            # Last enabled write to the same range. Opaque partial writers,
            # ambiguous drivers and unavailable history cannot establish absence.
            siblings = []
            for other, sel in self.writers[target]:
                if sel!=select:
                    left, right = fixed_interval(sel),fixed_interval(select)
                    if left and right and (left[1]<right[0] or right[1]<left[0]):
                        continue
                    return None
                if not other['sequential'] or other['process']!=a['process']:
                    return None
                siblings.append(other)
            for i in range(pos-1,-1,-1):
                outcomes = [self.active(w,timeline[i]) for w in siblings]
                if None in outcomes:
                    return None
                if any(outcomes):
                    # Multiple nonblocking assignments from the same process
                    # resolve in execution order, provided all enables are known.
                    enabled = [w for w,v in zip(siblings,outcomes) if v]
                    if len(enabled)>1 and not all(w['nonblocking'] for w in enabled):
                        return None
                    if enabled[-1]['id']!=a['id']:
                        return False
                    pos = i
                    break
            else:
                # No write in this observed window, or no earlier sample at all.
                return False if pos else None
        return True


def evidence(graph, proof, obs, cases):
    chain = assignments(graph,proof)
    blank = dict(fail_active=0,pass_active=0,unknown=len(cases),contrast=0,
                 fail_rate=0,bit_rate=0,example=None)
    if not chain or proof['possible']:
        return blank
    outcomes = [obs.reaches(chain,t) for t in obs.times]
    fail = [v for v,c in zip(outcomes,cases) if c['failed']]
    passed = [v for v,c in zip(outcomes,cases) if not c['failed']]
    nf, np = len(fail),len(passed)
    f,p = fail.count(True),passed.count(True)
    # Lower bound on excess activation. Count every unknown pass against
    # the hypothesis and never give a missing failure credit.
    diff = max(0,f*np-(p+passed.count(None))*nf) if np and nf else 0
    bit_hits = 0
    if len(chain[0]['target_accesses'])==1:
        signal, selection = chain[0]['target_accesses'][0]
        interval = fixed_interval(selection)
        if signal==obs.output and interval and 0<=interval[0]<=interval[1]<obs.width and (
                interval[1]-interval[0]+1 < obs.width):
            bit_hits = sum(v is True and c['failed'] and any(interval[0]<=b<=interval[1]
                           for b in c.get('mismatch_bits',[])) for c,v in zip(cases,outcomes))
    witness = next((i for i,(c,v) in enumerate(zip(cases,outcomes)) if c['failed'] and v is True),None)
    return dict(fail_active=f, pass_active=p, unknown=outcomes.count(None), contrast=diff,
                endpoint_tick=cases[witness]['samples'][-1] if witness is not None else None,
                fail_rate=f, bit_rate=bit_hits, example=witness)


def priority(arm, proof, facts):
    base = tuple(proof['priority'])
    if arm=='S':
        return base
    fail = (-facts['fail_rate'],*base)
    if arm=='F':
        return fail
    compare = (-facts['contrast'],*fail)
    if arm=='C':
        return compare
    require(arm=='H','unknown arm')
    return (-facts['bit_rate'],*compare)


def batches(pool, facts, arm, limits):
    order = {s:priority(arm,p,facts[s]) for s,p in pool.items()}
    groups, used, n = [],set(),0
    for _,same in groupby(sorted(pool,key=order.get),key=order.get):
        spans = sorted(same)
        lines = {i for _,lo,hi in spans for i in range(lo,hi+1)}
        fits = n+len(spans)<=limits['candidates'] and len(used|lines)<=limits['unique_lines']
        if fits:
            n += len(spans)
            used.update(lines)
        groups.append(dict(spans=spans,tail=n if fits else None))
    return groups


def render(store, groups, facts, budgets, summary):
    packets = []
    pending = [g for g in groups if g['tail']]
    for budget in budgets:
        packet = dict(summary,items=[])
        require(len(encoded(packet))<=budget, 'header budget')
        while pending:
            g = pending[0]
            extra = []
            for path,lo,hi in g['spans']:
                ident = store.add_span(path,lo,hi)
                ref = store.resolve(ident)
                extra.append(dict(id=ident,source=ref,tail=g['tail'],support=facts[path,lo,hi]))
            proposal = dict(packet,items=packet['items']+extra)
            if len(encoded(proposal))>budget:
                break
            packet = proposal
            pending.pop(0)
        packets.append(packet)
    return packets


def predict(folder, protocol):
    limits = protocol['limits']
    case = json.loads((folder/'case.json').read_text())
    validate(case,limits)
    scenarios = case['scenarios']
    failures = sum(c['failed'] for c in scenarios)
    if not failures:
        return dict(status='NO_FAILURE',route='NATIVE',arms={},compact=None)
    root = case['top']+'.'+case['observe']
    graph = elaborate(folder,dict(argv=['vcs','unit.sv'],rtl_files=['unit.sv'],top=case['top']))
    require(graph.nodes.get(root,{}).get('direction')=='Out','unbound port')
    pool, work = drivers(graph,[root],depth=limits['depth'],nodes=limits['states'],edges=limits['edges'])
    store = EvidenceStore(folder)
    trace = folder/'trace.vcd'
    status = 'CONTRAST'
    obs = None
    if not trace.is_file():
        status = 'NO_WAVE'
    elif trace.stat().st_size>limits['wave_bytes']:
        status = 'WAVE_LIMIT'
    else:
        try:
            obs = Observations(graph,read_vcd(trace),case,limits)
            facts = {k:evidence(graph,p,obs,scenarios) for k,p in pool.items()}
            if obs.unsafe or len(obs.domain)>1:
                status = 'UNSAFE_CLOCK'
            elif not pool or work['truncated']:
                status = 'NO_COMPLETE_CONE'
            elif min(failures,len(scenarios)-failures)<2:
                status = 'INSUFFICIENT_CONTRAST'
        except (ValueError,KeyError,IndexError,TypeError):
            status = 'UNUSABLE_WAVE'
    if status!='CONTRAST':
        facts = dict.fromkeys(pool,None)
    summary = dict(type='STRUCTURAL_HYPOTHESIS',status=status,failed=failures,
                   passed=len(scenarios)-failures,observe=case['observe'])
    arms = {}
    for arm in ('S','F','C','H'):
        group = batches(pool,facts,arm if status=='CONTRAST' else 'S',limits)
        visible = facts
        if arm=='S':
            visible = dict.fromkeys(pool,None)
        elif status=='CONTRAST' and arm in ('F','C'):
            keys = ('fail_active','example','endpoint_tick')
            if arm=='C':
                keys += ('pass_active','unknown','contrast')
            visible = {k:{name:v.get(name) for name in keys} for k,v in facts.items()}
        packets = render(store,group,visible,limits['packet_bytes'],summary)
        arms[arm] = dict(groups=group,packets=packets)
    leaders = next((g for g in arms['H']['groups'] if g['tail']),None)
    compact = None
    if (status=='CONTRAST' and leaders and leaders['tail']<=5 and
            all(facts[k]['contrast'] or facts[k]['bit_rate'] for k in leaders['spans'])):
        candidate = render(store,[leaders],facts,[limits['compact_bytes']],summary)[0]
        envelope = dict(route='EVIDENCE',status=status,evidence=candidate)
        if candidate['items'] and len(encoded(envelope))<=limits['compact_bytes']:
            compact = candidate
    return dict(status=status,route='EVIDENCE' if compact else 'NATIVE',arms=arms,compact=compact,
                work=work,probes=obs.probes if obs else 0,
                evidence=[dict(span=k,priority=p['priority'],facts=facts[k]) for k,p in pool.items()])
