"""Fourth-round fixed-pool public generation and independently frozen evaluation."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import resource
import subprocess
import time

from runtime.evidence.context_budget import cost
from runtime.evidence.log_compactor import compact
from runtime.hardware_debug import HardwareDebug
from runtime.localization.evidence_guided import POLICY
from runtime.localization.ranking_forensics import key
from runtime.phase16 import read, digest
from runtime.phase16f import canonical_sha, code_hashes, replay, evaluate


def generate_task(task, baseline, output, cache):
    name=task["challenge_id"]
    root=Path(task["source_trial"])/"packet"
    config=Path(task["hardware_config"])
    if digest(config)!=task["hardware_config_sha256"] or digest(root/"challenge.json")!=task["packet_sha256"]:
        raise ValueError("public seal mismatch")
    cfg={**read(config),**POLICY}
    started=time.monotonic()
    debug=HardwareDebug(root,cfg,cache_dir=cache)
    suite=debug.ranking_suite
    old=read(baseline/f"{name}.json")
    if suite["R5"]!=old["rankings"]["R5"]:
        raise ValueError("R5 differs from third-round fixed pool")
    pool={key(row) for row in suite["R5"]}
    for method,rows in suite.items():
        if len(rows)!=len(pool) or {key(row) for row in rows}!=pool:
            raise ValueError("candidate mismatch "+method)
    analysis=time.monotonic()-started
    shared=[item for item in debug.candidates if item["kind"]!="RTL"]
    # Fixed identical public context, candidate cap and budgets for the selector comparison.
    packets={f"R10/{mode}":replay(debug,suite["R10"],mode,shared) for mode in ("E0","E1","E2","E3","E4","E4-trace")}
    for mode in ("R5","R8","R9"):
        packets[f"{mode}/E4"]=replay(debug,suite[mode],"E4",shared)
    for mode in ("R10_no_checker","R10_no_transaction","R10_no_anomaly","R10_no_counterfactual"):
        packets[f"{mode}/E4-trace"]=replay(debug,suite[mode],"E4-trace",shared)
    total=sum(len((root/"source"/path).read_text(errors="replace").splitlines()) for path in cfg["compile"]["rtl_files"])
    if total!=old["total_lines"]:
        raise ValueError("denominator changed")
    data={"task":name,"policy":POLICY,"analysis_config_sha256":canonical_sha(cfg),
          "hardware_config_sha256":digest(config),"packet_sha256":digest(root/"challenge.json"),
          "input_hashes":debug.challenge["inputs"],"total_lines":total,"rankings":suite,"packets":packets,
          "compression":{"compression_ratio":1-cost(compact(debug.store))/(root/"failure.log").stat().st_size},
          "anomalies":dict(__import__("collections").Counter(e["type"] for e in debug.anomalies)),
          "observability":debug.contract_reports,"checker":debug.checker_analysis,
          "transaction":debug.transaction_analysis,"counterfactual":debug.counterfactual_analysis,
          "waveform":bool(debug.wave),"analysis_seconds":analysis,"runtime_seconds":time.monotonic()-started,
          "peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"analysis_breakdown":debug.analysis_breakdown,
          "baseline_ranking_matches":{mode:[(key(r),r["score"]) for r in suite[mode]]==[(key(r),r["score"]) for r in old["rankings"][mode]] for mode in [f"R{i}" for i in range(10)]}}
    (output/f"{name}.json").write_text(json.dumps(data))
    return name


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    gen=sub.add_parser("generate")
    for name in ("catalog","baseline","output","cache"):
        gen.add_argument("--"+name,type=Path,required=True)
    gen.add_argument("--jobs",type=int,default=3)
    ev=sub.add_parser("evaluate")
    for name in ("output","annotations","designs"):
        ev.add_argument("--"+name,type=Path,required=True)
    args=parser.parse_args()
    if args.action=="evaluate":
        result=evaluate(args.output,args.annotations,args.designs,policy=POLICY,schema="phase16L")
        print(json.dumps({"gate":result["gate"],"extra":result["extra"]}))
        return
    tasks=[t for t in read(args.catalog) if t["split"]=="development"]
    if len(tasks)!=6 or len({t["challenge_id"] for t in tasks})!=6:
        raise ValueError("six sealed development tasks required")
    old=read(args.baseline/"freeze.json")
    for name,digest_value in old["sha256"].items():
        if digest(args.baseline/name)!=digest_value:
            raise ValueError("third-round baseline changed")
    args.output.mkdir(mode=0o700)
    hashes=code_hashes()
    commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip()
    with ProcessPoolExecutor(max_workers=args.jobs,max_tasks_per_child=1) as pool:
        futures=[pool.submit(generate_task,t,args.baseline,args.output,args.cache) for t in tasks]
        names=[f.result() for f in futures]
    if code_hashes()!=hashes:
        raise ValueError("code changed during generation")
    (args.output/"generation-freeze.json").write_text(json.dumps({
        "commit":commit,"policy":POLICY,"code_hashes":hashes,"catalog_sha256":digest(args.catalog),
        "baseline_freeze_sha256":digest(args.baseline/"freeze.json"),"tasks":sorted(names),
        "sha256":{f"{n}.json":digest(args.output/f"{n}.json") for n in names}},indent=2))
    print("six public rankings and evidence traces frozen; no labels loaded")


if __name__=="__main__":
    main()
