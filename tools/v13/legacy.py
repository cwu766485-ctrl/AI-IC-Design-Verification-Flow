"""Trusted packet projection. Only the old synthetic main set."""
from pathlib import Path
import sys, shutil
from runtime.phase16 import read,digest
from tools.v12.offline import write
from tools.v12.transfer.diagnose import explain

old,out=map(Path,sys.argv[1:])
if explain(old)!=read('docs/v1.2/transfer/frontier.json'):
    raise ValueError('legacy seal')
(out/'public').mkdir(parents=True)
labels={n:r for n,r in read(old/'oracle/truth.json').items() if r['set']=='challenge'}
for n in labels:
    shutil.copytree(old/'public'/n,out/'public'/n)
write(out/'public/public.json',{n:digest(out/'public'/n/'challenge.json') for n in labels})
write(out/'truth.json',labels)
