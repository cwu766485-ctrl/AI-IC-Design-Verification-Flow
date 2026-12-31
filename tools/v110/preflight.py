"""Evaluator-only qualification of frozen inputs, before any repair trials."""
import argparse
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl
from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import require
from tools.v14r5.packet import measure, sources
from tools.v14r6.observe import record
from tools.v110.cohorts import hashes
from tools.v110.compat import profile

DOC = Path(__file__).resolve().parents[2]/'docs/v1.10'


def classify(public):
    files = read(public/'case.json')['files'] + ['bench.sv']
    manifest = CompileManifest.from_vcs(public, ['vcs','+incdir+.',*files], 'tb',
                                        rtl_files=files, timescale='1ns/1ps')
    _, _, summary = compile_rtl(public,manifest)
    errors = [d['code'] for d in summary['diagnostics'] if d['error']]
    if errors:
        require(set(errors)=={'DiagCode(UsedBeforeDeclared)'},'unsupported elaboration')
        return 'forward',len(errors)
    try:
        measure(public)
    except ValueError as exc:
        require(str(exc)=='unknown or unordered observation','unrecognized stream')
        return 'separate',0
    return 'strict',0


def qualify(root, *, observer=record, strict_replay=True):
    mode, errors = classify(root/'public')
    if strict_replay:
        require((mode=='strict')==(root/'precheck.json').is_file(), 'strict status drift')
    checks = {}
    with profile(mode):
        trace = observer(root/'public')
        for split in ('public','private','stress'):
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)/'packet'
                shutil.copytree(root/'public',folder)
                for item in ('bench.sv','case.json'):
                    shutil.copyfile(root/split/item, folder/item)
                case = read(folder/'case.json')
                expected = case['expected']
                before,width = measure(folder)
                if split=='public':
                    require((trace['values'],trace['width'])==(before,width),'probe drift')
                for f in sources(case):
                    shutil.copyfile(root/'private/rtl'/f,folder/f)
                after, w = measure(folder)
                require(w==width and before!=expected and after==expected,'control failure')
                checks[split]=dict(width=w,points=len(expected),fixed_errors=0,
                    original_errors=sum(x!=y for x,y in zip(before,expected,strict=True)))
    return dict(profile=mode,forward_errors=errors,probe_agreement=True,checks=checks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('a','b','out'):
        parser.add_argument(key,type=Path)
    args=parser.parse_args()
    pins=read(DOC/'selection.json')
    rows={}
    for key in ('a','b'):
        root=getattr(args,key)
        require(hashes(root)==pins[key]['files'],'sample data drift')
        for uid in read(root/'ids.json'):
            require(uid not in rows, 'duplicate')
            try:
                rows[uid]=qualify(root/uid)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                print(uid, type(exc).__name__,str(exc)[-300:])
                rows[uid]=dict(profile='blocked',error=type(exc).__name__)
            print(uid,rows[uid]['profile'],flush=True)
        require(hashes(root)==pins[key]['files'],'sample drift during check')
    save(args.out,rows)


if __name__=='__main__':
    main()
