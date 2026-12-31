"""Optional public RTL evidence and offline coupled repair search."""
import argparse
from hashlib import sha256
from pathlib import Path

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v14r5.packet import packet
from tools.v14r6.observe import record, table
from tools.v17.links import evidence
from tools.v17.repair import search


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ('packet','spec','out'):
        p.add_argument('--'+flag, type=Path, required=True)
    p.add_argument('--search', type=int, choices=(24,72), help='offline only, optional additional attempt cap')
    args = p.parse_args(argv)
    require(not args.out.resolve().is_relative_to(args.packet.resolve()), 'output inside input')
    args.out.mkdir(mode=0o700, parents=True)
    raw = args.spec.read_bytes()
    trace = record(args.packet)
    text, info = evidence(args.packet, trace, raw.decode())
    info.update(inputs=trace['inputs'], spec=sha256(raw).hexdigest(), simulations=1)
    if args.search:
        trial = search(args.packet, trace, cap=args.search)
        pick = trial['decisions']['joint'][str(args.search)]
        info.update(status=pick['status'], cap=args.search, simulations=trial['simulations'])
        save(args.out/'search.json', trial)
        if pick['selected']:
            edits = trial['results'][pick['selected']]['edits']
            save(args.out/'proposal.json', dict(root_cause='Public-only hypothesis, verify independently.', edits=edits))
    require(packet(args.packet)==trace['inputs'] and digest(args.spec)==info['spec'], 'input drift')
    (args.out/'brief.txt').write_text(text)
    (args.out/'trace.tsv').write_text(table(read(args.packet/'case.json'),trace))
    save(args.out/'selection.json', info)


if __name__ == '__main__':
    main()
