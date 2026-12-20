from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import sys,time,resource
from runtime.hardware_debug import HardwareDebug
from runtime.phase16 import read,digest
from tools.v12.offline import write
from tools.v13.model import run


def one(n):
    start=time.monotonic()
    root=Path('/packets')/n
    d=HardwareDebug(root,read(root/'config.json'))
    if sys.argv[1] in ('4', '5'):
        from tools.v13.independent import compare
        data=compare(d, contrast=sys.argv[1]=='5')
    else:
        data=run(d,sys.argv[1]=='3',sys.argv[1]!='1')
    out=Path('/output')/(n+'.json')
    write(out,data)
    return n,digest(out),time.monotonic()-start,resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


if __name__=='__main__':
    names=read('/packets/public.json')
    if not all(n.isalnum() and digest(Path('/packets')/n/'challenge.json')==s for n,s in names.items()):
        raise ValueError('seal')
    with ProcessPoolExecutor(5) as pool:
        rows=list(pool.map(one,sorted(names,reverse=sys.argv[2]=='reverse')))
    write(Path('/output/perf.json'),{n:[t,r] for n,h,t,r in rows})
    write(Path('/output/freeze.json'),{n:h for n,h,t,r in sorted(rows)})
