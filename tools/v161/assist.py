"""Conservative repair assistance. The optional offline search spends additional simulations."""
import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import read, save, digest
from tools.v14r2.spectrum import require
from tools.v14r5.packet import measure, packet
from tools.v14r6.observe import record, table, MAX_BRIEF
from tools.v15.focus import render
from tools.v161.edits import portfolios
from tools.v161.repair import apply_answer


def signature(case, trace):
    """Only exact, repeated relationships across the complete public trace."""
    expected, got = case['expected'], trace['values']
    bad = [i for i,(a,b) in enumerate(zip(expected,got,strict=True)) if a!=b]
    if len(bad)<2:
        return ''
    rows = []
    diffs = Counter(expected[i]^got[i] for i in bad)
    if len(diffs)==1:
        rows.append(f"Every mismatch has XOR {next(iter(diffs)):x} ({len(bad)} samples).")
    if len(set(expected))>=3 and all(got[i]==expected[i-1] for i in range(1,len(got))):
        rows.append('Every actual after sample 0 equals the preceding expected sample.')
    if not rows and len(bad)<len(got):
        rows.append(f"Last failure #{bad[-1]}. Actual {got[bad[-1]]:x}, expected {expected[bad[-1]]:x}.")
    return ' '.join(rows)


def evidence(folder,trace,spec):
    """Keep the V1.5 source text intact. No unconstrained predicted probe is appended."""
    body,info=render(folder,trace,spec)
    case=read(folder/'case.json')
    extra=signature(case,trace)
    if extra and len((body+'\n'+extra).encode())<=MAX_BRIEF:
        body+='\n'+extra
    else:
        extra=''
    info.update(bytes=len(body.encode()),supplement=extra)
    require(packet(folder)==trace['inputs'],'source changed')
    return body,info


def answer(candidate):
    return dict(root_cause='Single-site '+candidate['kind']+' hypothesis. Requires independent verification.',
                edits=[candidate['edit']])


def experiment(folder, candidate, width):
    with TemporaryDirectory() as tmp:
        target=Path(tmp)/'trial'
        shutil.copytree(folder,target)
        try:
            tree=apply_answer(target,answer(candidate))
        except ValueError:
            return dict(status='REJECTED',simulations=0)
        try:
            values,bits=measure(target)
        except (ValueError,subprocess.SubprocessError) as e:
            return dict(status=type(e).__name__,simulations=1)
        mismatches=sum(a!=b for a,b in zip(values,read(folder/'case.json')['expected'],strict=True))
        return dict(status='PASS' if bits==width and not mismatches else 'FAIL',
                    mismatches=mismatches,width=bits,tree=tree,simulations=1)


def search(folder,trace,strategies=('guided',)):
    pool,orders=portfolios(folder,trace)
    tested,choices={},{}
    for strategy in strategies:
        indices=orders[strategy]
        for i in indices:
            if i not in tested:
                tested[i]=experiment(folder,pool[i],trace['width'])
        ok=[i for i in indices if tested[i]['status']=='PASS']
        choices[strategy]=dict(tried=indices,passing=ok,first=ok[0] if ok else None,
                status='UNIQUE' if len(ok)==1 else 'AMBIGUOUS' if ok else 'UNKNOWN')
    require(trace['inputs']==packet(folder),'public source drift')
    return dict(count=len(pool),choices=choices,simulations=sum(r['simulations'] for r in tested.values()),
                candidates={str(i):dict(**pool[i],result=r) for i,r in tested.items()})


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('packet','spec','out'):
        p.add_argument('--'+name,required=True,type=Path)
    p.add_argument('--search',action='store_true',
                   help='offline only: test up to 24 one-site variants, in addition to the original')
    args=p.parse_args(argv)
    require(not args.out.resolve().is_relative_to(args.packet.resolve()),'output inside input')
    args.out.mkdir(mode=0o700,parents=True)
    spec=args.spec.read_bytes()
    trace=record(args.packet)
    body,info=evidence(args.packet,trace,spec.decode())
    info.update(inputs=trace['inputs'],spec=sha256(spec).hexdigest(),simulations=1)
    if args.search:
        report=search(args.packet,trace)
        choice=report['choices']['guided']
        info.update(status=choice['status'],simulations=1+report['simulations'])
        if choice['status']=='UNIQUE':
            save(args.out/'proposal.json',answer(report['candidates'][str(choice['first'])]))
        save(args.out/'search.json',report)
    require(digest(args.spec)==info['spec'] and packet(args.packet)==trace['inputs'],'input drift')
    (args.out/'brief.txt').write_text(body)
    (args.out/'trace.tsv').write_text(table(read(args.packet/'case.json'),trace))
    save(args.out/'selection.json',info)


if __name__=='__main__':
    main()
