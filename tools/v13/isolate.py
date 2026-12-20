from tools.v12.transfer.experiment import ROOT,HELPERS,PACKAGE,WORKER
import sys,subprocess,pyslang
from pathlib import Path
from runtime.phase16 import digest,read
from tools.v12.offline import write


def execute(run,stage):
    if stage not in ('1','2','3','4'):
        raise ValueError('unknown stage')
    venv, deps = Path(sys.prefix), Path(pyslang.__file__).resolve().parents[1]
    if venv == Path("/usr") or deps == Path("/"):
        raise ValueError("use an isolated Python environment")
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--ro-bind", "/usr", "/usr",
           "--ro-bind", "/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
           "--setenv", "HOME", "/tmp", "--setenv", "PATH", "/usr/bin",
           "--setenv", "PYTHONPATH", str(deps), "--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
    for path in (venv, deps):
        cmd.extend(["--ro-bind", str(path), str(path)])
    allowed = [*HELPERS, Path("runtime"), Path("configs/v1.2/protocol.json")]
    allowed += [Path("tools/v12") / (s + ".py") for s in ("offline", "phase23", "contracts", "witness", "__init__")]
    allowed += [PACKAGE / (s + ".py") for s in WORKER]
    allowed += [Path('tools/v13')/(s+'.py') for s in ('__init__','model','worker','monitor','structure','drivers','independent') if (ROOT/'tools/v13'/(s+'.py')).exists()]
    for p in allowed:
        cmd.extend(['--ro-bind',str(ROOT/p),'/code/'+str(p)])
    cmd.extend(['--ro-bind',str(run/'public'),'/packets','--chdir','/code'])
    for order in ('forward','reverse'):
        dest=run/order
        dest.mkdir(mode=0o700)
        subprocess.run(cmd+['--bind',str(dest),'/output','--',sys.executable,'-m','tools.v13.worker',stage,order],
                       env={'PATH':'/usr/bin','LANG':'C.UTF-8'},check=True)
    sha=digest(run/'forward/freeze.json')
    if sha!=digest(run/'reverse/freeze.json'):
        raise ValueError('replay drift')
    write(run/'seal.json',dict(predictions=sha,public=digest(run/'public/public.json'),truth=digest(run/'truth.json'),
          code={str(p):digest(ROOT/p) for p in allowed if (ROOT/p).is_file()}))


if __name__=='__main__':
    execute(Path(sys.argv[1]).resolve(),sys.argv[2])
