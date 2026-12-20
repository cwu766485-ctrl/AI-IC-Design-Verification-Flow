"""Paper trail before one-shot generation of two disjoint offline panels."""
from pathlib import Path
from tools.v14.preflight import snapshot
from tools.v14r2.isolation import ROOT, CFG, digest, method, read, save, require

COHORTS = ('panel','public_ip')


def registration():
    code = [Path('tools/v14r2')/(name+'.py') for name in
            ('freeze','isolation','panel','panel_designs','public_ip','advantage')]
    code.extend(Path('configs/v1.4/r2')/(name+'.json') for name in
                ('protocol','public_ip','panel','advantage'))
    return dict(method=method(),tools=snapshot(),registered={str(p):digest(ROOT/p) for p in code},
                parent=read(CFG/'protocol.json')['parent'], fit=False, real_trials=0)


def lock(out):
    require(all(not (out/name).exists() for name in COHORTS),'confirmation already generated')
    save(out/'frozen.json',registration())


def verify_lock(out):
    require(read(out/'frozen.json')==registration(),'frozen method changed')
