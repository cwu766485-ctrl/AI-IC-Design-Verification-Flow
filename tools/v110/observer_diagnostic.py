"""Post-freeze diagnostic for rejected internal probes. Never selects repairs."""
import argparse
from pathlib import Path
import subprocess
from unittest.mock import patch

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import require
from tools.v14r5.packet import measure
from tools.v14r6 import observe
from tools.v110.compat import profile
from tools.v110.cohorts import hashes
from tools.v110.preflight import classify, DOC


def diagnose(folder):
    mode, _ = classify(folder)
    original = observe.sample_plan
    with profile(mode):
        raw, width = measure(folder)
        try:
            observe.record(folder)
        except subprocess.CalledProcessError as exc:
            unbound = exc.stderr.count(b'Unable to bind wire/reg/memory')
            require(unbound>0,'unknown failure')
        else:
            raise ValueError('no failed probes')
        with patch.object(observe,'sample_plan',lambda d,p:(original(d,p)[0],{})):
            trace = observe.record(folder)
    require((raw,width)==(trace['values'],trace['width']), 'port observation drift')
    return dict(unbound_probes=unbound,mode=mode,points=len(raw),width=width,
                port_only_agreement=True,repair_trials=0)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('a','b','out'):
        parser.add_argument(arg,type=Path)
    args=parser.parse_args()
    info=read(DOC/'preflight.json')
    pins=read(DOC/'selection.json')
    rows={}
    for key in pins:
        root=getattr(args,key)
        require(hashes(root)==pins[key]['files'], 'data drift')
        for uid in read(root/'ids.json'):
            if info[uid]['profile']=='blocked':
                rows[uid]=diagnose(root/uid/'public')
    save(args.out,rows)
