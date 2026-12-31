"""Structural links for coupled repairs, independent of identifier spelling."""
from collections import defaultdict, deque
from dataclasses import dataclass

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import require
from tools.v14r5.packet import packet, sources
from tools.v14r6.observe import MAX_BRIEF
from tools.v16.trace_graph import graph_trace
from tools.v161.assist import evidence as baseline


@dataclass
class Links:
    # Actual elaborated identities, used only for equality and reachability.
    sites: dict
    upstream: dict
    ranks: dict

    def relation(self, a, b):
        x = self.sites.get(a, set())
        y = self.sites.get(b, set())
        if x & y:
            return 0
        if any(self.upstream.get(k, set()) & y for k in x):
            return 1
        if any(self.upstream.get(k, set()) & x for k in y):
            return 1
        return 2


def index(trace, edges):
    adjacent = defaultdict(set)
    for row in edges:
        adjacent[row['target']].add(row['signal'])
    sites = defaultdict(set)
    ranks = {}
    for proof in trace['dependencies']:
        f, lo, hi = proof['span']
        if hi - lo > 64:
            continue
        for line in range(lo, hi+1):
            site = f, line
            sites[site].add(proof['target'])
            rank = tuple(proof['priority'])
            ranks[site] = min(ranks.get(site, rank), rank)
    upstream = {}
    for target in set().union(*sites.values()):
        seen, queue = {target}, deque([(target, 0)])
        while queue:
            node, depth = queue.popleft()
            if depth == 4:
                continue
            for parent in adjacent.get(node, ()):
                if parent not in seen:
                    seen.add(parent)
                    queue.append((parent, depth+1))
            if len(seen) > 256:
                # Reject the whole ambiguous fan-in, never a lexical prefix.
                seen = {target}
                break
        upstream[target] = seen - {target}
    return Links(dict(sites), upstream, ranks)


def links(folder, trace):
    case = read(folder/'case.json')
    return index(trace, graph_trace(folder, case, trace)['dependencies'])


def episodes(expected, actual):
    """Report sampled runs, not cycle durations or inferred transactions."""
    mask = common = count = 0
    onsets, resumptions = [], []
    previous = False
    for i, (x, y) in enumerate(zip(expected, actual, strict=True)):
        diff = x ^ y
        if diff:
            mask |= diff
            common = common & diff if count else diff
            count += 1
            if not previous:
                onsets.append(i)
        elif previous:
            resumptions.append(i)
        previous = bool(diff)
    if not count:
        return ''
    return (f'{len(onsets)} failing checkpoint runs. First starts {onsets[:4]}, '
            f'first returns to match {resumptions[:4]}. '
            f'Wrong bits in every failure 0x{common:x}, intermittent 0x{mask ^ common:x}.')


def related_sites(trace, graph, files):
    # Prefer siblings that write the same target, then paths across boundaries.
    order = {f:j for j,f in enumerate(files)}
    ordered = sorted(enumerate(trace['dependencies']), key=lambda x:(
        x[1]['priority'], order[x[1]['span'][0]], x[1]['span'][1:]))
    entries = []
    seen = set()
    for _, d in ordered:
        f, start, end = d['span']
        if start == end and (f,start) not in seen and (f,start) in graph.sites:
            entries.append((f,start))
            seen.add((f,start))
        if len(entries) == 64:
            break
    choices = []
    for j, a in enumerate(entries):
        for k, b in enumerate(entries[:j]):
            relation = graph.relation(a,b)
            if relation < 2:
                choices.append(((max(j,k)//8, relation, a[0] == b[0], j+k), a,b,relation))
    used = set()
    for _,a,b,rel in sorted(choices, key=lambda r:r[0]):
        if a in used or b in used:
            continue
        used.update((a,b))
        yield a,b,rel


def evidence(folder, trace, spec):
    body, info = baseline(folder, trace, spec)
    case = read(folder/'case.json')
    extra = episodes(case['expected'], trace['values'])
    notes, pairs = [], []
    if extra and len((body+'\n'+extra).encode()) <= MAX_BRIEF:
        notes.append(extra)
        graph = links(folder, trace)
        texts = {name:(folder/name).read_text().splitlines() for name in sources(case)}
        for a,b,rel in related_sites(trace, graph, texts):
            for f,n in (a,b):
                require(f in texts and 1 <= n <= len(texts[f]), 'invalid citation')
            relation = ('common write target' if rel == 0 else 'possible dependency within four edges')
            line = f'{a[0]}:{a[1]} and {b[0]}:{b[1]} ({relation}).'
            if not pairs:
                line = 'Static links only. Check other update paths before editing.\n'+line
            if len('\n'.join([body,*notes,line]).encode()) <= MAX_BRIEF:
                notes.append(line)
                pairs.append([list(a),list(b),rel])
            if len(pairs) >= 4:
                break
    text = '\n'.join([body,*notes])
    require(packet(folder) == trace['inputs'] and len(text.encode()) <= MAX_BRIEF, 'input or length')
    info.update(bytes=len(text.encode()), linked=pairs, episodes=bool(notes))
    return text, info
