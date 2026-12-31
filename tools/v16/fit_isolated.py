"""Fit in a disconnected mount namespace with only the registered numeric training export."""
import argparse
from pathlib import Path
import subprocess
import sys

from tools.v14.isolate import sandbox, ENV
from tools.v16.learn import digest, read


def train(folder, out):
    data = folder/'actions.jsonl'
    if digest(data) != read(folder/'training.json')['actions_sha']:
        raise ValueError('training input drift')
    out.mkdir(mode=0o700)
    files = {'/input/actions.jsonl':data}
    for name in ('policy.py','learn.py'):
        files['/code/tools/v16/'+name] = Path(__file__).with_name(name)
    cmd = sandbox(files)+['--bind',str(out.resolve()),'/fit','--chdir','/code','--',
        sys.executable,'-B','-m','tools.v16.learn','fit','/input/actions.jsonl','/fit/model']
    subprocess.run(cmd,check=True,timeout=180,env=dict(ENV,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1'))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('export',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    train(args.export,args.out)
