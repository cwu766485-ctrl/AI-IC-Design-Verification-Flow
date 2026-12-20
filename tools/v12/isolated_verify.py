"""Reproduce R13 verification inside a public-input-only bubblewrap mount namespace."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ("catalog","baseline","previous","supplemental","frozen","venv","dependencies","output"):
        parser.add_argument("--"+field,type=Path,required=True)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[2]
    args.output.mkdir(mode=0o700)
    cmd=["/usr/bin/bwrap","--unshare-all","--ro-bind","/usr","/usr","--ro-bind","/lib64","/lib64","--proc","/proc","--dev","/dev","--tmpfs","/tmp", "--setenv","HOME","/tmp","--setenv","PATH",str(args.venv/"bin")+":/usr/bin","--setenv","PYTHONPATH",str(args.dependencies)]
    allowed=[root,args.catalog,args.baseline,args.previous,args.supplemental,args.frozen,args.venv,args.dependencies]
    catalog=json.loads(args.catalog.read_text())
    for task in catalog:
        if task["split"]=="development":
            allowed.extend((Path(task["source_trial"])/"packet",Path(task["hardware_config"])))
    for path in allowed:
        cmd.extend(("--ro-bind",str(path),str(path)))
    cmd.extend(["--bind",str(args.output),"/work/results","--chdir",str(root),"--",str(args.venv/"bin/python"),"-m","tools.v12.phase23","verify",
        "--catalog",str(args.catalog),"--baseline",str(args.baseline),"--previous",str(args.previous),"--supplemental",str(args.supplemental),"--frozen",str(args.frozen),
        "--cache","/work/results/cache","--output","/work/results/verified","--jobs","2"])
    return subprocess.run(cmd, env={"PATH":"/usr/bin","LANG":"C.UTF-8"},check=False).returncode


if __name__=="__main__":sys.exit(main())
