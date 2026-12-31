"""Explicit research entry point. Only public evidence is available here."""
import argparse
from pathlib import Path

from tools.v14r2.isolation import save
from tools.v14r2.spectrum import require
from tools.v110.compat import profile, PROFILES
from tools.v110.replica.observer import record
from tools.v112 import replica, search


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--packet',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--profile',choices=PROFILES,default='strict')
    p.add_argument('--cap',type=int,choices=(24,192),default=24)
    p.add_argument('--replication',action='store_true',help='use the separate structural study')
    args=p.parse_args(argv)
    run = replica.run if args.replication else search.run
    require(not args.out.resolve().is_relative_to(args.packet.resolve()),'output inside input')
    args.out.mkdir(mode=0o700,parents=True)
    try:
        with profile(args.profile):
            evidence=record(args.packet)
            report=run(args.packet,evidence,cap=args.cap)
    except search.ERRORS as error:
        save(args.out/'analysis-error.json', dict(status='ERROR', error=type(error).__name__))
        p.exit(1, f'Analysis failed. No patch proposed ({type(error).__name__}).\n')
    decision=report['decisions'][f'D{args.cap}']
    save(args.out/'search.json',dict(report,profile=args.profile))
    save(args.out/'selection.json',dict(decision,cap=args.cap,inputs=report['inputs']))
    if decision['selected']:
        edits=report['results'][decision['selected']]['edits']
        save(args.out/'proposal.json',dict(edits=edits,root_cause='Public replay only. Verify independently.'))
    print(decision['status'],len(decision['attempts']),'attempts',report['simulations'],'simulations')


if __name__=='__main__':
    main()
