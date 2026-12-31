"""Offline parameter and statement-block repair on a trusted public packet, at most 24 patch attempts."""
import argparse
from pathlib import Path

from tools.v14r2.isolation import save
from tools.v14r2.spectrum import require
from tools.v14r6.observe import record
from tools.v19.search import run


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--packet',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    args = p.parse_args(argv)
    require(not args.out.resolve().is_relative_to(args.packet.resolve()),'output inside input')
    args.out.mkdir(mode=0o700,parents=True)
    report = run(args.packet,record(args.packet),compare=False)
    decision = report['decisions']['blocks']
    save(args.out/'search.json',report)
    save(args.out/'selection.json',dict(decision,**{k:report[k] for k in
          ('proxy','prior','generation','simulations','inputs')}))
    if decision['selected']:
        edits = report['results'][decision['selected']]['edits']
        save(args.out/'proposal.json',dict(root_cause='Public-only hypothesis. Verify on independent tests.',
                                          edits=edits))
    print(decision['status'],report['simulations'],'Icarus runs including original')
