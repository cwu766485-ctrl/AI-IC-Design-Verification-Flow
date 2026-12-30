"""Single public packet worker. No credentials, hidden tests or reference RTL."""
import json
from pathlib import Path
import resource
import sys

from tools.v14r2.spectrum import encoded
from tools.v14r3 import engine


def run(mode):
    limits=json.loads(Path('/policy.json').read_text())['limits']
    resource.setrlimit(resource.RLIMIT_FSIZE,(8*1024*1024,8*1024*1024))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    attempts=[]
    simulator=engine.simulate
    def counted(*args):
        attempts.append(True)
        return simulator(*args)
    engine.simulate=counted
    try:
        result=engine.observe(Path('/packet'),mode,limits)
        if len(encoded(result['report']))>limits['bytes']:
            raise ValueError('response too large')
    except (ValueError,KeyError,IndexError,TypeError,OverflowError,RuntimeError) as exc:
        result=dict(report=dict(mode=mode,status='UNSUPPORTED',error=type(exc).__name__),
                    ranks={},probes=[])
    finally:
        engine.simulate=simulator
    result['report']['attempts']=len(attempts)
    Path('/output/result.json').write_bytes(encoded(result))


if __name__=='__main__':
    run(sys.argv[1])
