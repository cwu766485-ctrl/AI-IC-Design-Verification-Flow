"""Isolated inference. Only the public packet manifest and optional weights/waves."""
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import resource
import sys
import time

from runtime.hardware_debug import HardwareDebug
from tools.v14.admit import analyze


def save(path, obj):
    with path.open('xb') as stream:
        data = json.dumps(obj, separators=(',', ':'), allow_nan=False).encode()
        stream.write(data)
        return hashlib.sha256(data).hexdigest()


def one(n):
    from bridge import deliver
    path = Path('/packets') / n
    started = time.perf_counter()
    debug = HardwareDebug(path, json.loads((path / 'config.json').read_text()))
    load = time.perf_counter() - started
    records, perf = analyze(debug, model, Path('/waves')/(n+'.vcd'), deliver, config, extract)
    sha = save(Path('/output')/(n+'.json'), records)
    perf.update(load=load, wall=time.perf_counter()-started, rss_kib=resource.getrusage(0).ru_maxrss)
    return n, sha, perf


if __name__ == '__main__':
    extract = sys.argv[1] == 'features'
    config = json.loads(Path('/policy.json').read_text())
    names = sorted(json.loads(Path('/packets/public.json').read_text()), reverse=sys.argv[2]=='reverse')
    try:
        model = json.loads(Path('/model.json').read_text())
    except (FileNotFoundError, ValueError):
        model = None
    with ProcessPoolExecutor(max_workers=4) as pool:
        rows = sorted(pool.map(one, names))
    save(Path('/output/freeze.json'), {n: sha for n, sha, _ in rows})
    save(Path('/output/perf.json'), {n: perf for n, _, perf in rows})
