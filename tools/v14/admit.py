"""Atomic source admission. Only public RTL and checker paths enter this module."""
from itertools import groupby
from collections import Counter
from time import perf_counter
from runtime.localization.ranking_forensics import key
from runtime.localization.temporal_slice import TemporalSlicer
from runtime.waveform.vcd_reader import read_vcd
from tools.v12.transfer.localize import priorities
from tools.v13.drivers import drivers
from tools.v13.monitor import bind
from tools.v13.portfolio import elaborate, exceptions, prioritize
from tools.v13.structure import supplement
from tools.v14.rank_infer import FEATURES, score


def area(keys):
    return {(p, i) for p, lo, hi in keys for i in range(lo, hi + 1)}


def fits(items, budget):
    return len(items) <= budget[0] and len(area(items)) <= budget[1]


def choose(must, order, budget):
    """Skip infeasible ties together. No key derived from a filename or offset."""
    selected = dict.fromkeys(must)
    used = area(selected)
    log = []
    if not fits(selected, budget):
        return None, log
    for value, members in groupby(sorted((k for k in order if k not in selected),
                                         key=order.get), key=order.get):
        batch = list(members)
        extra = area(batch) - used
        left = [budget[0] - len(selected), budget[1] - len(used)]
        reason = [label for label, size, space in zip(('count', 'lines'),
                  (len(batch), len(extra)), left) if size > space]
        log.append(dict(priority=value, spans=batch, before=left, extra=len(extra), refused=reason))
        if not reason:
            selected.update(dict.fromkeys(batch))
            used.update(extra)
    return selected, log


def features(graph, support, old, keys, observed):
    writers = Counter(s for a in graph.constructs if a['kind'] == 'ASSIGNMENT'
                      for s, _ in a['target_accesses'])
    output = {}
    for k in keys:
        p = support.get(k, {})
        trail = p.get('path', ())
        writes = [graph.constructs[i] for typ, i, *_ in trail if typ == 'write']
        if not trail:
            writes = [graph.constructs[graph.edges[i]['assignment']] for i in p.get('backward', ())
                      if graph.edges[i].get('assignment') is not None]
        distance = len(trail or p.get('backward', ()))
        a = writes[-1] if writes else {}
        clocks = sorted({c['signal'] for w in writes for c in w.get('clocks', [])})
        unknown = not distance or bool(p.get('possible')) or len(clocks) > 1 or any(
            w.get('sequential') and not w.get('clocks') for w in writes)
        target = p.get('target')
        x = dict.fromkeys(FEATURES, 0)
        if distance:
            # A source span may be shared by instances or by different selected writes.
            forward = old.get(k, {}).get('forward', ())
            edge = graph.edges[forward[-1]] if forward else {}
            both = (bool(forward) and edge.get('target') == target and
                    edge.get('assignment') == a.get('id') and a.get('id') is not None and
                    len(a.get('target_accesses', ())) == 1 and
                    a['target_accesses'][0][1] is None)
            x.update(inverse_distance=1/(1+distance),
                     inverse_reg_depth=1/(1+sum(int(w['sequential']) for w in writes)),
                     on_control=int(not unknown and (p['kind'] == 'CONTROL' or bool(a.get('guards')))),
                     on_observed_bit=int(not unknown and target == observed and
                                         graph.nodes[target].get('width') == 1),
                     both_paths=int(not unknown and both),
                     unique_driver=int(not unknown and writers[target] == 1))
        x['uncertain'] = int(unknown)
        output[k] = dict(x=x, clocks=clocks, guards=a.get('guards', []),
                         selection='may' if unknown else 'resolved',
                         instance=target.rpartition('.')[0] if target else None,
                         accesses=a.get('target_accesses', []), write=a.get('id'))
    return output


def dynamic(graph, metadata, wave_path):
    if not wave_path or not wave_path.is_file():
        return {}
    wave = read_vcd(wave_path)
    # Only a single direct instance below the bench is supported. Do not guess aliases.
    prefixes = {'.'.join(n.split('.')[:2]) for n in wave.signals if n.count('.') >= 2}
    if len(prefixes) != 1:
        return {}
    prefix = prefixes.pop()
    aliases = {n: prefix + '.' + n.split('.', 1)[1] for n in graph.nodes if '.' in n}
    slicer = TemporalSlicer(graph, wave, aliases=aliases)
    evidence = {}
    for k, meta in metadata.items():
        if meta['write'] is None or meta['x']['uncertain'] or len(meta['clocks']) != 1:
            continue
        a = graph.constructs[meta['write']]
        if len(a['targets']) != 1 or len(a['clocks']) != 1 or a['clocks'][0]['edge'] != 'PosEdge':
            continue
        clock = aliases.get(meta['clocks'][0])
        if clock not in wave.signals:
            continue
        edges = [t for t, val in wave.transitions(clock) if val == '1' and
                 wave.value(clock, t, before=True) == '0']
        for lag, t in enumerate(reversed(edges[-8:])):
            val = slicer.value(a['targets'][0], None, t, True)
            if not val or set(val) - set('01'):
                continue
            # Never promote an indeterminate guard, address or cross-domain path.
            active = bool(a['guards']) and slicer.assignment_active(a, t) is True
            evidence.setdefault(k, dict(active=False, lag=lag, time_fs=t))
            if active:
                evidence[k] = dict(active=True, lag=lag, time_fs=t)
                break
    return evidence


def ranking(base, support, selected, order, binding, event, learned):
    pool = {k: base[k] for k in base if k in selected}
    # V1.3 renders complete admitted ties in canonical order. This never splits a batch.
    for k in sorted(selected):
        if k not in pool:
            p = support[k]
            pool[k] = dict(path=k[0], start_line=k[1], end_line=k[2], score=0.0,
                           kinds=[p['kind']], signals=[p['source'], p['target']],
                           reasons=['checker-directed AST path'])
    rows, groups = [], []
    for _, members in groupby(sorted(pool, key=order.get), key=order.get):
        batch = list(members)
        bounds = [len(rows)+1, len(rows)+len(batch)]
        for k in batch:
            row = dict(pool[k], rank=len(rows)+1)
            if k in support:
                trace = dict(basis='STATIC_HYPOTHESIS', event_id=event, evidence_id=binding[2],
                             signal=binding[0], uncertain=True)
                fs = dict(row.get('ranking_features', {}))
                fs['traces'] = {**fs.get('traces', {}), 'static': trace}
                row['ranking_features'] = fs
            if k in support or learned:
                groups.append(dict(span=k, bounds=bounds, **support.get(k, {})))
            rows.append(row)
    return rows, groups


def analyze(debug, model, wave_path, deliver, protocol, extract=False):
    start = perf_counter()
    base = {key(r): r for r in debug.ranking}
    shared = [i for i in debug.candidates if i['kind'] != 'RTL']
    p0 = deliver(debug, list(base.values()), shared, dict(groups=[]))
    binding, detail = bind(debug, alpha=True)
    support, old, stream, meta, work = {}, {}, {}, {}, {}
    if binding:
        wait, event, citation = binding
        debug.store.resolve(citation)
        graph = elaborate(debug.root / 'source', debug.config['compile'])
        stream, work['E'] = drivers(graph, [wait])
        stream = dict(sorted(stream.items(), key=lambda item: (item[1]['priority'], item[0])))
        supplement(graph)
        old, work['S'] = priorities(graph, wait, event)
        merged = {k: v for k, v in stream.items() if k in old}
        merged.update({k: dict(p, priority=(2, *p['priority'])) for k, p in old.items() if k not in stream})
        merged.update(stream)
        support = prioritize(merged, exceptions(graph, stream))
        work.update(graph_edges=len(graph.edges), constructs=len(graph.constructs))
    universe = list(dict.fromkeys([*support, *base]))
    sizes = {p: len(debug.store.public_path('source/'+p).read_text().splitlines())
             for p in debug.config['compile']['rtl_files']}
    if any(not 1 <= lo <= hi <= sizes.get(p, 0) for p, lo, hi in universe):
        raise ValueError('invalid span')
    # The monitor citation is always delivered as shared context, never as RTL.
    strong = [k for k in base if debug.failure.get('source') in (k[0], 'source/'+k[0])
              and k[1] <= (debug.failure.get('line') or 0) <= k[2]]
    static = {k: support[k]['priority'] if k in support else (9,) for k in universe}
    common = perf_counter() - start
    stamp = perf_counter()
    if binding:
        meta = features(graph, support, old, universe, wait)
    feature_time = perf_counter()-stamp
    result = dict(p0=p0, strong=strong, S=list(old), E=list(stream), work=work, binding=detail,
                  universe=[dict(span=k, proof=support.get(k), meta=meta.get(k)) for k in universe],
                  arms={}, log={})
    if extract:
        return result, dict(common=common, features=feature_time)
    times = {}
    relative = (len(base)*6//5, len(area(base))*6//5)
    fixed = protocol['budgets']['fixed']
    arms = [('A0', True, relative), ('A1', False, relative), ('A2', True, fixed)]
    arms += [(arm, False, fixed) for arm in ('A3','A4','A5')]
    for cap in protocol['budgets']['curve']:
        arms.extend([(f'keep{cap[0]}', True, cap), (f'swap{cap[0]}', False, cap)])
    for arm, retain, budget in arms:
        before = perf_counter()
        order, fallback = static, None
        if not binding:
            fallback = 'UNBOUND'
        elif arm == 'A4':
            try:
                order = {k: (-score(model, meta[k]['x']),) for k in universe}
            except (ValueError, KeyError, TypeError, OverflowError):
                fallback = 'BAD_MODEL_OR_FEATURE'
        elif arm == 'A5':
            observed = dynamic(graph, meta, wave_path)
            result['dynamic'] = [dict(span=k, **v) for k, v in observed.items()]
            if observed:
                order = {k: (int(not observed.get(k, {}).get('active')), int(k not in observed),
                             *static[k]) for k in universe}
            else:
                fallback = 'NO_USABLE_WAVE'
        must = list(base) if retain or not binding else strong
        selected, log = choose(must, order, budget)
        result['log'][arm] = dict(budget=budget, batches=log, fallback=fallback,
                                  blocked=selected is None, retain=retain)
        if selected is not None:
            rows, groups = ranking(base, support, selected, order, binding,
                                   debug.failure['event_id'], arm == 'A4' and not fallback)
            audit = dict(groups=groups, rejected=[b['spans'] for b in log if b['refused']])
            ready = perf_counter()
            result['arms'][arm] = deliver(debug, rows, shared, audit) if binding else p0
        else:
            ready = perf_counter()
        end = perf_counter()
        times[arm] = dict(analysis=common+ready-before+(feature_time if arm in ('A4','A5') else 0),
                          serialization=end-ready)
    return result, dict(arms=times, features=feature_time, common=common)
