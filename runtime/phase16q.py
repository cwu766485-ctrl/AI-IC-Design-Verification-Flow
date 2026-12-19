"""Fifth-round development-only frozen generation and separate evaluation."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import resource
import subprocess
import time

from runtime.evidence.context_budget import cost
from runtime.evidence.log_compactor import compact
from runtime.evidence.evidence_packet import rtl_candidates
from runtime.hardware_debug import HardwareDebug
from runtime.localization.transaction_contrast import POLICY
from runtime.localization.ranking_forensics import key, intersects
from runtime.phase16 import read, digest
from runtime.phase16f import canonical_sha, code_hashes, exact_delivery, evaluate, rank_metrics

QUERIES = ({"action":"investigate","budget":12000},{"action":"evidence","level":"L2"},
           {"action":"expand","method":"get_ranked_suspects","args":{"offset":200,"limit":100}})


def query_run(debug):
    started=time.monotonic()
    records=[]
    for request in QUERIES:
        reply=debug.query(request)
        record=exact_delivery(debug,reply)
        record["reply_sha256"]=canonical_sha(reply)
        record["state_sha256"]=canonical_sha({"sent":sorted(debug.sent),"delivered":sorted(debug.delivered),
                                             "ranges":debug.exact_ranges,"bytes":debug.total_estimate})
        records.append(record)
    return {"queries":records,"runtime_seconds":time.monotonic()-started,"candidate_limit":200,
            "mapped_rtl_candidates":sum(i["kind"]=="RTL" for i in debug.candidates),
            "clipped_ranked_spans":sum(r["end_line"]-r["start_line"]>15 for r in debug.ranking[:200])}


def generate_task(task, baseline, output, cache):
    name=task["challenge_id"]
    config=Path(task["hardware_config"])
    root=Path(task["source_trial"])/"packet"
    if digest(config)!=task["hardware_config_sha256"] or digest(root/"challenge.json")!=task["packet_sha256"]:
        raise ValueError("public seal mismatch")
    cfg={**read(config),**POLICY}
    started=time.monotonic()
    debug=HardwareDebug(root,cfg,cache_dir=cache)
    analysis=time.monotonic()-started
    audit=debug.contrast_audit
    old=read(baseline/f"{name}.json")
    original=old["rankings"]
    suite={**original}
    for mode in ("R5","single_temporal"):
        if debug.ranking_suite[mode]!=original[mode]:
            raise ValueError("frozen baseline changed")
    for mode in ("R11","R11_local","R11_contrast"):
        suite[mode]=debug.ranking_suite[mode]
    suite["R10_fixed"]=debug.ranking_suite["R10"]
    # Full transaction and checker ablations, independently constructed.
    for mode in ("R10_fixed_no_transaction","R10_fixed_no_checker"):
        obj=HardwareDebug(root,{**cfg,"ranking_mode":mode},cache_dir=cache)
        suite[mode]=obj.ranking
    pool={key(r) for r in original["R5"]}
    if any(len(rows)!=len(pool) or {key(r) for r in rows}!=pool for rows in suite.values()):
        raise ValueError("fixed pool changed")
    shared=[i for i in debug.candidates if i["kind"]!="RTL"]
    packets={}
    independent={}
    comparisons=[(mode,"E1") for mode in ("single_temporal","R8","R10","R10_fixed","R10_fixed_no_transaction","R10_fixed_no_checker","R11_local","R11_contrast","R11")]
    comparisons.extend(("R11",mode) for mode in ("E0","E4","E4-trace"))
    for mode,selector in comparisons:
        label=f"{mode}/{selector}"
        runtime_mode="R10" if mode=="R10_fixed" else mode
        debug.ranking_mode=runtime_mode
        debug.ranking=suite[mode]
        debug.config={**cfg,"ranking_mode":runtime_mode,"evidence_mode":selector}
        debug.candidates=shared+rtl_candidates(debug.store,debug.ranking[:200])
        debug.init_delivery_state()
        packets[label]=query_run(debug)
        if mode=="R10":
            # Historical R10 is independently reconstructed by the detached
            # fourth-round checkout; current R10 is the corrected implementation.
            continue
        fresh=HardwareDebug(root,{**cfg,"ranking_mode":runtime_mode,"evidence_mode":selector},cache_dir=cache)
        if fresh.ranking!=suite[mode]:
            raise ValueError("independent ranking differs")
        independent[label]=query_run(fresh)
    comparisons_audit={label:{"reply_matches":[a["reply_sha256"]==b["reply_sha256"] for a,b in zip(packets[label]["queries"],row["queries"])],
                              "state_matches":[a["state_sha256"]==b["state_sha256"] for a,b in zip(packets[label]["queries"],row["queries"])]}
                       for label,row in independent.items()}
    # The formal packet uses a fresh normal runtime object.
    packets.update({"independent/"+label:row for label,row in independent.items()})
    if packets["R11/E1"]["queries"]!=independent["R11/E1"]["queries"]:
        raise ValueError("formal shared and independent runtime differ")
    total=sum(len((root/"source"/path).read_text(errors="replace").splitlines()) for path in cfg["compile"]["rtl_files"])
    if total!=old["total_lines"]:
        raise ValueError("denominator changed")
    data={"task":name,"policy":POLICY,"analysis_config_sha256":canonical_sha(cfg),
          "hardware_config_sha256":digest(config),"packet_sha256":digest(root/"challenge.json"),
          "input_hashes":debug.challenge["inputs"],"total_lines":total,"rankings":suite,"packets":packets,
          "compression":{"compression_ratio":1-cost(compact(debug.store))/(root/"failure.log").stat().st_size},
          "anomalies":{},"waveform":bool(debug.wave),"analysis_seconds":analysis,"runtime_seconds":time.monotonic()-started,
          "peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"analysis_breakdown":debug.analysis_breakdown,
          "observability":debug.contract_reports,"contrast_audit":audit,"runtime_comparisons":comparisons_audit,
          "checker":debug.checker_analysis,"transaction":debug.transaction_analysis,
          "numeric_parse_changed":any(debug.checker_analysis[k]!=old["checker"].get(k) for k in ("expected","actual","xor_mask")),
          "transaction_status_changed":debug.transaction_analysis["status"]!=old["transaction"]["status"],
          "weak_transaction_removed":old["transaction"]["status"] in {"MATCHED_LATEST_LAUNCH","MATCHED_ID"}}
    (output/f"{name}.json").write_text(json.dumps(data))
    return name


def evaluate_q(output, annotations, designs, destination):
    destination.mkdir(mode=0o700)
    summary=evaluate(output,annotations,designs,policy=POLICY,schema="phase16Q",evaluation_dir=destination)
    labels=read(annotations)
    eligible_hits=[]
    for row in summary["tasks"]:
        name=row["task"]
        raw=read(output/f"{name}.json")
        audit=raw["contrast_audit"]["R11"]
        eligible=audit["eligible"]
        hits=sum(any(intersects(span,label) for label in labels[name]) for span in eligible)
        base=row["methods"]["single_temporal"]["first_rank"]
        optimistic=1 if hits else base
        eligible_hits.append(optimistic)
        row["evidence_audit"]={"eligible":len(eligible),"eligible_relevant":hits,
                               "selected":audit["prefix_size"],"pass_count":audit["pass_count"],
                               "same_as_base":audit["same_as_base"],"gaps":raw["contrast_audit"]["gap_counts"],
                               "ceiling_rank":optimistic}
        for method,ranking in raw["rankings"].items():
            metrics=row["methods"][method]
            first=metrics["first_rank"]
            score=ranking[first-1]["score"] if first else None
            metrics["first_score"]=score
            metrics["tie_count"]=sum(r["score"]==score for r in ranking) if first else 0
            for k in (5,20,200):
                metrics[f"recall_at_{k}"]=rank_metrics(ranking[:k],labels[name],raw["total_lines"])["relevant_rtl_recall"]
    summary["promotion_ceiling"]={"ranks":eligible_hits,"top5":sum(r is not None and r<=5 for r in eligible_hits),
                                  "mrr":sum(1/r for r in eligible_hits if r)/6}
    summary["promotion_ceiling"]["pass"]=summary["promotion_ceiling"]["top5"]>=4 and summary["promotion_ceiling"]["mrr"]>=0.4
    summary["generation_dir"]=str(output.resolve())
    summary["status"]="WAITING_BUDGET_APPROVAL" if all(summary["gate"].values()) else "BLOCKED_OFFLINE_GATE"
    (destination/"summary.json").write_text(json.dumps(summary,indent=2))
    (destination/"freeze.json").write_text(json.dumps({"commit":read(output/"generation-freeze.json")["commit"],
        "sha256":{"summary.json":digest(destination/"summary.json")}},indent=2))
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    gen=sub.add_parser("generate")
    for name in ("catalog","baseline","output","cache"):
        gen.add_argument("--"+name,type=Path,required=True)
    gen.add_argument("--jobs",type=int,default=3)
    ev=sub.add_parser("evaluate")
    for name in ("output","annotations","designs","evaluation"):
        ev.add_argument("--"+name,type=Path,required=True)
    args=parser.parse_args()
    if args.action=="evaluate":
        summary=evaluate_q(args.output,args.annotations,args.designs,args.evaluation)
        print(json.dumps({"gate":summary["gate"],"extra":summary["extra"],"ceiling":summary["promotion_ceiling"]}))
        return
    tasks=[t for t in read(args.catalog) if t["split"]=="development"]
    if len(tasks)!=6 or len({t["challenge_id"] for t in tasks})!=6:
        raise ValueError("six development tasks required")
    seal=read(args.baseline/"generation-freeze.json")
    if set(seal["sha256"])!={f"{t['challenge_id']}.json" for t in tasks}:
        raise ValueError("baseline generation scope differs")
    for name,expected in seal["sha256"].items():
        if digest(args.baseline/name)!=expected:
            raise ValueError("baseline generation changed")
    args.output.mkdir(mode=0o700)
    hashes=code_hashes()
    commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip()
    with ProcessPoolExecutor(max_workers=args.jobs,max_tasks_per_child=1) as pool:
        names=[future.result() for future in [pool.submit(generate_task,t,args.baseline,args.output,args.cache) for t in tasks]]
    if hashes!=code_hashes():
        raise ValueError("analysis code changed during generation")
    (args.output/"generation-freeze.json").write_text(json.dumps({"commit":commit,"policy":POLICY,"code_hashes":hashes,
        "catalog_sha256":digest(args.catalog),"baseline_freeze_sha256":digest(args.baseline/"generation-freeze.json"),
        "tasks":sorted(names),"sha256":{f"{name}.json":digest(args.output/f"{name}.json") for name in names}},indent=2))
    print("six development rankings frozen; no annotations read")


if __name__=="__main__":
    main()
