"""Public-only single-case RTL feedback. No writes to the user's design."""
import argparse
import inspect
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from runtime.localization.ranking_forensics import key
from tools.v14.isolate import sandbox
from tools.v14r2.isolation import ROOT, SOURCE, digest, read, require, save
from tools.v14r2.spectrum import encoded

POLICY = ROOT/'configs/v1.4/r3/protocol.json'
MODULES = [path for path in SOURCE if str(path)!='tools/v14r2/worker.py'] + [
    Path('tools/v14r3')/(m+'.py') for m in ('edits','engine','worker')]


def packet(folder,mode):
    require(mode in ('observe','review','probe'), 'unknown mode')
    expected={'unit.sv','case.json','bench.sv'}
    if mode=='review':
        expected.add('candidate.sv')
    require(folder.is_dir() and not folder.is_symlink() and
            {p.name for p in folder.iterdir()}==expected, 'unexpected packet contents')
    seal={}
    for name in sorted(expected):
        path=folder/name
        require(path.is_file() and not path.is_symlink() and path.stat().st_nlink==1
                and path.stat().st_size<=2**22,'unsafe or oversized input')
        seal[name]=digest(path)
    return seal


def execute(folder, out, mode):
    started=time.monotonic()
    seal=packet(folder,mode)
    require(not out.resolve().is_relative_to(folder.resolve()),'output inside input')
    out.mkdir(mode=0o700,parents=True)
    exe=shutil.which('iverilog')
    require(exe and shutil.which('vvp'),'Icarus unavailable')
    base=Path(exe).resolve().parent.parent
    require(Path(shutil.which('vvp')).resolve().parent==base/'bin','Icarus paths differ')
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp)
        helper=tmp/'key.py'
        helper.write_text(inspect.getsource(key))
        mounts={'/code/'+str(p):ROOT/p for p in MODULES}
        mounts['/code/runtime/localization/ranking_forensics.py']=helper
        mounts['/policy.json']=POLICY
        # Bind regular files individually. No other case, oracle, or repository is mounted.
        mounts.update({'/packet/'+n:folder/n for n in seal})
        command=sandbox(mounts)
        if not base.is_relative_to('/usr'):
            require(base!=Path('/') and (base/'lib/ivl').is_dir(),'dedicated Icarus prefix required')
            for name in ('bin/iverilog','bin/vvp','lib/ivl'):
                command+=['--ro-bind',str(base/name),str(base/name)]
        work=tmp/'out'
        work.mkdir()
        command+=['--symlink','usr/bin','/bin','--setenv','PATH',str(base/'bin')+':/usr/bin',
                  '--chdir','/code','--bind',str(work),'/output','--',sys.executable,
                  '-B','-m','tools.v14r3.worker',mode]
        subprocess.run(command,check=True,timeout=300,stdin=subprocess.DEVNULL,
                       env={'PATH':'/usr/bin','LANG':'C.UTF-8'})
        raw=work/'result.json'
        require(raw.is_file() and not raw.is_symlink(),'missing worker response')
        result=read(raw)
    require(seal==packet(folder,mode),'public packet changed')
    report=result['report']
    require(len(encoded(report))<=read(POLICY)['limits']['bytes'],'oversized report')
    save(out/'result.json',result)
    save(out/'summary.json',report)
    save(out/'receipt.json',dict(inputs=seal,result=digest(out/'result.json'),
                                 summary=digest(out/'summary.json'),policy=digest(POLICY),
                                 elapsed_seconds=time.monotonic()-started))
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('observe','review','probe'),
                        help='one replay, before/after review, or costly offline search')
    parser.add_argument('--input',type=Path,required=True,help='trusted self-contained RTL packet')
    parser.add_argument('--out',type=Path,required=True,help='new private directory')
    args=parser.parse_args(argv)
    try:
        report=execute(args.input,args.out,args.mode)['report']
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        print(encoded(dict(status='BLOCKED',reason=type(exc).__name__)).decode(),file=sys.stderr)
        return 2
    print(encoded(report).decode())
    if args.mode=='review':
        return 0 if report['status']=='PUBLIC_PASS' else 1
    return 0 if report['status'] in ('REPRODUCED','NO_FAILURE','HYPOTHESIS','ABSTAIN') else 2


if __name__=='__main__':
    sys.exit(main())
