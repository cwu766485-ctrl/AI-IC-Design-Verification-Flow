"""Independent elaborated write index. No ranking, name heuristics or legacy support input."""
from collections import defaultdict, deque

from runtime.hardware.graph_store import fixed_interval
from runtime.localization.ranking_forensics import key


def overlap(a, b):
    return a is None or b is None or max(a[0], b[0]) <= min(a[1], b[1])


def drivers(graph, roots, *, depth=20, nodes=1200, edges=6000):
    """Walk from observed outputs to writes, including writes with no RHS signal.

    Signal strings serve only as elaborated symbol identities. A path records
    source construct IDs or port edge IDs, not text matches. Unknown selections
    retain may-dependencies. Never infer that a guard fired or addresses matched.
    """
    writes = defaultdict(list)
    incoming = defaultdict(list)
    ports = defaultdict(list)
    precise = {(e['source'], e['target']) for e in graph.edges
               if e.get('recovered') == 'exact_port_concatenation'}
    for a in graph.constructs:
        if a['kind'] == 'ASSIGNMENT':
            for signal, select in a['target_accesses']:
                writes[signal].append((a, select))
    for i, e in enumerate(graph.edges):
        if e['kind'] == 'PORT':
            if (e['source'], e['target']) not in precise or e.get('recovered'):
                ports[e['target']].append((i, e))
        elif e['kind'] == 'DATA' and e.get('assignment') is not None:
            incoming[e['assignment'], e['target']].append(e)

    queue = deque((s, None, (), False) for s in dict.fromkeys(roots))
    seen, proofs = set(), {}
    work = dict(nodes=0, edges=0, truncated=False)

    def spend():
        if work['edges'] >= edges:
            work['truncated'] = True
            return False
        work['edges'] += 1
        return True

    def record(loc, role, path, uncertain, signal, source):
        if not loc:
            return
        span = key(loc)
        priority = (int(uncertain), len(path), role)
        if span not in proofs or priority < proofs[span]['priority']:
            proofs[span] = dict(priority=priority, path=path, possible=uncertain,
                                target=signal, source=source, kind='CONTROL' if role else 'DATA')

    while queue:
        signal, bits, path, possible = queue.popleft()
        state = signal, bits, possible
        if state in seen:
            continue
        if len(path) >= depth or len(seen) >= nodes:
            work['truncated'] |= bool(writes[signal] or ports[signal])
            continue
        seen.add(state)
        work['nodes'] += 1
        for a, selector in writes[signal]:
            if not spend():
                return proofs, work
            selected = fixed_interval(selector)
            if not overlap(bits, selected):
                continue
            uncertain = possible or (selector is not None and selected is None)
            trail = path + (('write', a['id'], bits, selected),)
            record(a['source'], 0, trail, uncertain, signal, signal)
            for guard in a['guards']:
                for src, sel in guard['reads']:
                    if not spend():
                        return proofs, work
                    interval = fixed_interval(sel)
                    maybe = uncertain or (sel is not None and interval is None)
                    record(guard['source'], 1, trail, maybe, signal, src)
                    queue.append((src, interval, trail, maybe))
            # Builder splits packed concatenations into per-operand target ranges.
            for e in incoming[a['id'], signal]:
                if not spend():
                    return proofs, work
                if not overlap(bits, fixed_interval(e.get('target_select'))):
                    continue
                src = e['source']
                if graph.nodes.get(src, {}).get('kind') not in ('SIGNAL', 'PORT', 'MEMORY'):
                    continue
                sel = e.get('source_select')
                interval = fixed_interval(sel)
                queue.append((src, interval, trail, uncertain or (sel is not None and interval is None)))
        for i, e in ports[signal]:
            if not spend():
                return proofs, work
            src = e['source']
            a, b = e.get('target_select'), e.get('source_select')
            target, source = fixed_interval(a), fixed_interval(b)
            if not overlap(bits, target):
                continue
            maybe = possible or (a is not None and target is None) or (b is not None and source is None)
            if a is None and b is None and graph.nodes[src].get('width') == graph.nodes[signal].get('width'):
                source = bits
            queue.append((src, source, path + (('port', i, target, source),), maybe))
    return proofs, work
