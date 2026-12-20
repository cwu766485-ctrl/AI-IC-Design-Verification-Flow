"""Export and re-open a strictly whitelisted, de-identified V1.2 feedback ZIP."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import zipfile

ROOT=Path(__file__).resolve().parents[2]
REPORTS=("REPORT_CN.md","baseline.md","phase20-recall.md","phase21-static.md","overfitting-audit.md","phase22-contracts.md","phase23-offline.md","phase24-cost.md","phase25-plan.md","phase26-generalization.md","reproduce.md")
DATA=("gates.json","plan-only.json","metering-schema.json","access-audit.json","pool-audit.json","pool-delta.csv","static-ranking.csv","pool.csv","ablation.csv","failure-funnel.csv","wording-matrix.csv","witness-audit.json","replay.csv","robustness-results.json")
REDACT={"baseline.md","phase20-recall.md","phase21-static.md","overfitting-audit.md"}
PRIVATE=re.compile(r"/(?:var/tmp|home/[^/\s]+|tmp)/[^\s`\"'<>]*")
SECRET=re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})\b")


def sha(data):return hashlib.sha256(data).hexdigest()


def package(destination):
    destination=destination.resolve()
    if destination.is_relative_to(ROOT) or destination.exists():raise ValueError("feedback destination must be new and outside repository")
    entries={}
    for name in (*REPORTS,*DATA):
        content=(ROOT/"docs/v1.2"/name).read_text()
        if name in REDACT:content=PRIVATE.sub("[PRIVATE_PATH]",content)
        entries[name]=content.encode()
    for name in ("protocol.json","closure-protocol.json","contract-fixtures.json"):
        entries["synthetic/"+name]=(ROOT/"configs/v1.2"/name).read_bytes()
    revision=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    changes=subprocess.check_output(["git","diff","--name-status","4538f22c2eaea4d6b036df02f073431697641cd4",revision],cwd=ROOT,text=True)
    entries["changed-files.txt"]=changes.encode()
    for name,data in entries.items():
        if PRIVATE.search(data.decode()) or SECRET.search(data.decode()):raise ValueError("unredacted path or credential in "+name)
    manifest={"schema":"v12-offline-feedback","branch":"aicflow-v1.2-robust-cost-aware-rtl-debug","source_commit":revision,"r13_implementation":"4a4493f","evaluation_implementation":"6e2549a","baseline":"4538f22c2eaea4d6b036df02f073431697641cd4","sha256":{name:sha(data) for name,data in entries.items()}}
    entries["manifest.json"]=json.dumps(manifest,indent=2).encode()
    with zipfile.ZipFile(destination,"x",compression=zipfile.ZIP_DEFLATED) as archive:
        for name,data in sorted(entries.items()):archive.writestr(name,data)
    with TemporaryDirectory(prefix="verify-v12-feedback-") as tmp, zipfile.ZipFile(destination) as archive:
        if set(archive.namelist())!=set(entries) or archive.testzip() is not None:raise ValueError("zip membership or CRC verification failed")
        archive.extractall(tmp)
        for name,data in entries.items():
            if (Path(tmp)/name).read_bytes()!=data:raise ValueError("zip content differs")
    return {"verified":True,"files":len(entries),"sha256":sha(destination.read_bytes()),"bytes":destination.stat().st_size,"source_commit":revision}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--output",type=Path,required=True);args=p.parse_args()
    print(json.dumps(package(args.output),indent=2))
