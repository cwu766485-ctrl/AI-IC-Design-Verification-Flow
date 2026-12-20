"""Post-hoc admission audit. Reuse predictions without reselecting a method."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

from runtime.phase16 import read
from tools.v13.close import close
from tools.v13.evaluate import table


def funnel(root):
    rows = defaultdict(Counter)
    for packet, label in read(root / 'truth.json').items():
        data = read(root / 'forward' / (packet + '.json'))
        base = data['arms']['base']['spans']
        arm = data['arms']['contrast']
        flagged = [g['span'] for g in arm['audit']['groups'] if g.get('peer_count')]
        target = label['target']

        def hit(spans, path='unit.sv'):
            return any(p == path and lo <= target <= hi for p, lo, hi in spans)

        supported = hit(data.get('stream', []))
        admitted = hit(arm['spans'])
        delivered = any(hit(q['citations'], 'source/unit.sv') for q in arm['replies'][:2])
        count = rows[label['set'], label['variant'], len(base)]
        count.update(n=1, stream=int(supported), in_base=int(hit(base)),
                     flagged=int(bool(flagged)), flagged_target=int(hit(flagged)),
                     in_pool=int(admitted), two=int(delivered),
                     no_admission=int(supported and not admitted), no_delivery=int(admitted and not delivered))
    return [dict(dataset=s, variant=v, base=n, slots=n//5, **c) for (s,v,n),c in sorted(rows.items())]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('dev','old','panel','output'):
        parser.add_argument('--'+arg, type=Path, required=True)
    args = parser.parse_args()
    close(args.dev, args.old, args.panel)
    if args.output.exists():
        raise FileExistsError(args.output)
    table(args.output, funnel(args.dev) + funnel(args.panel))
