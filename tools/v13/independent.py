"""Opt-in comparison. The independent stream is built before and outside the control."""
from runtime.localization.ranking_forensics import key
from runtime.v12.pool import lines
from tools.v12.transfer.localize import priorities, recover
from tools.v12.transfer.predict import deliver
from tools.v13.drivers import drivers
from tools.v13.model import rank
from tools.v13.monitor import bind
from tools.v13.structure import supplement


def compare(debug):
    base = debug.ranking
    shared = [i for i in debug.candidates if i['kind'] != 'RTL']
    baseline = deliver(debug, base, shared, dict(groups=[]))
    binding, detail = bind(debug, alpha=True)
    if not binding:
        return dict(arms=dict(base=baseline, matched=baseline, full=baseline), fallback=True)
    wait, event, citation = binding
    debug.store.resolve(citation)
    graph = recover(debug)
    stream, work = drivers(graph, [wait])
    sizes = {p: len(debug.store.public_path('source/' + p).read_text().splitlines())
             for p in debug.config['compile']['rtl_files']}
    for p, lo, hi in stream:
        if not 1 <= lo <= hi <= sizes.get(p, 0):
            raise ValueError('invalid write span')
    stream = dict(sorted(stream.items(), key=lambda item: (item[1]['priority'], item[0])))
    supplement(graph)
    old, _ = priorities(graph, wait, event)
    matched = {k: v for k, v in stream.items() if k in old}
    # Retain old-only spans in both arms. They have no write-index distance.
    for k, proof in old.items():
        if k not in stream:
            matched[k] = dict(proof, priority=(2, *proof['priority']))
    arms = dict(base=baseline)
    for name, pool in [('matched', matched), ('full', {**matched, **stream})]:
        rows, audit = rank(debug, base, graph, binding, pool, False, structural=True)
        if (not set(map(key, base)) <= set(map(key, rows)) or len(rows)*5 > len(base)*6
                or len(lines(rows))*5 > len(lines(base))*6):
            raise ValueError('P0 or budget')
        arms[name] = deliver(debug, rows, shared, audit)
    return dict(arms=arms, stream=list(stream), novel=[k for k in stream if k not in old],
                proofs=list(stream.values()), work=work, binding=detail)
