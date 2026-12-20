"""No training, labels, hidden tests, corpus code or model calls."""
import json
from pathlib import Path
import resource
import sys
import time
from tools.v14r2.spectrum import predict, encoded


def run(packets, policy, output, reverse):
    timings = {}
    for path in sorted(packets.iterdir(),reverse=reverse):
        start = time.perf_counter()
        try:
            result = predict(path,policy)
        except (ValueError, KeyError, OSError, IndexError, TypeError) as error:
            result = dict(status='UNSUPPORTED',route='NATIVE',arms={},compact=None,
                          error_type=type(error).__name__)
        raw = encoded(result)
        (output/(path.name+'.json')).write_bytes(raw)
        timings[path.name] = dict(seconds=time.perf_counter()-start,
                                  peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    (output/'timings.json').write_bytes(encoded(timings))


if __name__=='__main__':
    run(Path('/inputs'),json.loads(Path('/policy.json').read_text()),Path('/output'),
        sys.argv[1]=='reverse')
