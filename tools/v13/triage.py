"""Print local static review hints for explicit observable(s) on trusted RTL."""
import argparse
from itertools import groupby
import json
from pathlib import Path

from tools.v13.drivers import drivers
from tools.v13.portfolio import elaborate, exceptions, prioritize


def inspect(root, config, observe, limit=20):
    if not 1 <= len(observe) <= 24 or not 1 <= limit <= 200:
        raise ValueError('expected 1–24 roots and 1–200 candidates')
    graph = elaborate(root, config)
    if any(graph.nodes.get(s, {}).get('kind') not in ('SIGNAL', 'PORT', 'MEMORY') for s in observe):
        raise ValueError('unresolved observable; supply exact elaborated symbol names')
    raw, work = drivers(graph, observe)
    support = prioritize(raw, exceptions(graph, raw))
    order = sorted(support, key=lambda k: (support[k]['priority'], k))
    rows = []
    for _, members in groupby(order, key=lambda k: support[k]['priority']):
        batch = list(members)
        end = len(rows) + len(batch)
        if end > limit:
            break
        for path, lo, hi in batch:
            proof = support[path, lo, hi]
            peers = proof['peer_count']
            rows.append(dict(file=path, start=lo, end=hi, group_end=end, signal=proof['target'],
                             role=proof['kind'], possible_selection=proof['possible'],
                             distance=len(proof['path']), uniform_peers=peers))
    return dict(status='STATIC_HYPOTHESIS' if rows else 'NO_HINTS', observed=observe,
                traversal=work, available=len(order), omitted=len(order)-len(rows), candidates=rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--top', required=True)
    p.add_argument('--rtl', action='append', required=True, help='relative file; repeat in compile order')
    p.add_argument('--observe', action='append', required=True, help='fully qualified signal')
    p.add_argument('--limit', type=int, default=20)
    a = p.parse_args()
    cfg = dict(argv=['vcs', *a.rtl], top=a.top, rtl_files=a.rtl)
    print(json.dumps(inspect(a.root, cfg, a.observe, a.limit), indent=2))


if __name__ == '__main__':
    main()
