"""One-time trusted evaluation for the frozen P1/R13/E5 development run."""
import argparse
import csv
import json
from pathlib import Path
from fractions import Fraction
from statistics import mean

from runtime.localization.ranking_forensics import key, intersects
from runtime.phase16 import digest, read
from runtime.phase16f import rank_metrics, packet_metrics
from runtime.v12.pool import lines
from tools.v12.offline import PROTOCOL, verify_freeze, write
from tools.v12.phase23 import verify, GROUPS
from tools.v12.pool_evaluate import pool_metrics, hits


def semantic_gate(group_end, deliveries):
    return {"retrieval":group_end is not None and group_end<=200,"delivery":any(deliveries[:2])}


def group_bounds(ranking, first):
    if first is None: return None
    score=ranking[first-1]["score"]
    lo=hi=first
    while lo>1 and ranking[lo-2]["score"]==score: lo-=1
    while hi<len(ranking) and ranking[hi]["score"]==score: hi+=1
    return [lo,hi]


def csv_write(path, rows):
    keys=list(dict.fromkeys(k for row in rows for k in row))
    with path.open("x",newline="") as stream:
        w=csv.DictWriter(stream,keys,lineterminator="\n");w.writeheader();w.writerows(rows)


def evaluate(args):
    seal=verify(args.frozen,"generate"); replay=verify(args.verification,"verify")
    if replay["generation_sha256"]!=digest(args.frozen/"freeze.json") or not all(all(r.values()) for r in replay["matches"].values()): raise ValueError("independent replay mismatch")
    previous=verify_freeze(args.previous,"generate"); audit=verify_freeze(args.audit,"audit")
    supp=read(args.supplemental/"freeze.json")
    if supp["generation_sha256"]!=digest(args.previous/"freeze.json") or supp["audit_sha256"]!=digest(args.audit/"freeze.json"):raise ValueError("supplemental seal mismatch")
    for name,sha in supp["sha256"].items():
        if Path(name).name!=name or digest(args.supplemental/name)!=sha:raise ValueError("supplemental changed")
    if digest(args.annotations)!=PROTOCOL["annotations_sha256"] or digest(args.designs)!=PROTOCOL["designs_sha256"]:raise ValueError("evaluation input changed")
    labels=read(args.annotations); designs=read(args.designs)
    if set(labels)!=set(seal["tasks"]):raise ValueError("annotation scope mismatch")
    # New private consumption receipt, exclusive directory creation. The same
    # output path cannot be reused for a second formal evaluation.
    args.output.mkdir(mode=0o700)
    write(args.output/"consumption.json",{"generation":digest(args.frozen/"freeze.json"),"verification":digest(args.verification/"freeze.json"),"annotation_sha256":digest(args.annotations),"status":"CONSUMED"})
    groups=[]; pools=[]; summaries={}; funnels=[]
    for task in seal["tasks"]:
        raw=read(args.frozen/(task+".json")); p=read(args.previous/(task+".json")); a=read(args.audit/(task+".json")); s=read(args.supplemental/(task+".json")); truth=labels[task]
        pm=pool_metrics(p["base"],p["pool"],p["delta"],p["ablations"],a["candidates"],s["fanout_control"],truth)
        pm.update(task=task,denominator=len(truth),p0_hits=len(hits(p["base"],truth)),p1_hits=len(hits(p["pool"],truth)),p0_count=len(p["base"]),p1_count=len(p["pool"]),p0_lines=len(lines(p["base"])),p1_lines=len(lines(p["pool"])))
        pools.append(pm)
        summaries[task]={}
        for mode in GROUPS:
            ranks=raw["ranking"][mode]; delivery=raw["delivery"][mode]
            metrics=rank_metrics(ranks,truth,raw["total_lines"]); packets=packet_metrics(delivery,truth,raw["total_lines"])
            first=metrics["first_rank"]
            per={"task":task,"group":mode,"candidate_count":len(ranks),"unique_lines":len(lines(ranks)),"denominator":len(truth),"hit_count":len(hits(ranks,truth)),
                 "first_rank":first,"score_group":group_bounds(ranks,first),"top1":bool(first and first<=1),"top5":bool(first and first<=5),"rr":1/first if first else 0,
                 "positive_recall":len(hits([r for r in ranks if r["score"]>0],truth))/len(truth),"zero_recall":len(hits([r for r in ranks if not r["score"]],truth))/len(truth),
                 "recall5":len(hits(ranks[:5],truth))/len(truth),"recall20":len(hits(ranks[:20],truth))/len(truth),"recall200":len(hits(ranks[:200],truth))/len(truth),"macro_recall":metrics["relevant_rtl_recall"],
                 "log_compression":raw["log_compression"],"wall_seconds":raw["seconds"],"peak_rss_kib":raw["peak_rss_kib"],**packets}
            if mode=="main":
                span_group={tuple(x["span"]):x["bounds"] for x in raw["static"]["groups"]}
                semantic=next((span_group[key(row)] for row in ranks if key(row) in span_group and any(intersects(row,l) for l in truth)),None)
                per["semantic_group"]=semantic
                per["promoted_count"]=len(raw["selected"])
                per["promoted_relevant"]=sum(any(intersects({"path":span[0],"start_line":span[1],"end_line":span[2]},l) for l in truth) for span in raw["selected"])
            groups.append(per); summaries[task][mode]=per
        m=summaries[task]["main"]
        funnels.append({"task":task,"labels":len(truth),"pool":pm["p1_hits"],"positive":round(m["positive_recall"]*len(truth)),"top200":round(m["recall200"]*len(truth)),"first_packet":round(m["initial_recall"]*len(truth)),"two_packet":round(m["two_query_recall"]*len(truth)),"third_hit":m["fallback_hit"],"agent_use":"NOT_RUN","verified_patch":"NOT_RUN"})
    agg={mode:{"top1":sum(r[mode]["top1"] for r in summaries.values()),"top5":sum(r[mode]["top5"] for r in summaries.values()),"mrr":mean(r[mode]["rr"] for r in summaries.values()),"recall":mean(r[mode]["macro_recall"] for r in summaries.values()),"first_hit":sum(r[mode]["initial_hit"] for r in summaries.values()),"two_hit":sum(r[mode]["hit_within_two"] for r in summaries.values()),"initial_recall":mean(r[mode]["initial_recall"] for r in summaries.values()),"two_recall":mean(r[mode]["two_query_recall"] for r in summaries.values()),"redundancy":mean(r[mode]["redundancy"] for r in summaries.values()),"citation_errors":sum(r[mode]["citation_failures"] for r in summaries.values())} for mode in GROUPS}
    main,b0=agg["main"],agg["B0"]
    macro=sum((Fraction(r["p1_hits"],r["denominator"]) for r in pools),Fraction())/6
    retained=[t for t,r in summaries.items() if r["B0"]["top1"]]
    task02=next(t for t in summaries if not read(args.frozen/(t+".json"))["waveform"])
    m=summaries[task02]["main"]
    sem=m.get("semantic_group")
    gates={"G20_recall":macro>=Fraction(85,100),"G20_no_regression":all(r["p1_hits"]>=r["p0_hits"] for r in pools),
           "original_start":main["top5"]>=4 and main["mrr"]>=.4 and macro>=Fraction(7,10) and m["log_compression"]>=.95 and main["citation_errors"]==0,
           "original_extra":main["top1"]>=2 and main["first_hit"]>=4 and main["initial_recall"]>=.3 and main["two_hit"]>=5 and main["redundancy"]<=.1,
           "research":main["top5"]>=5 and main["mrr"]>=.6 and macro>=Fraction(85,100) and m["log_compression"]>=.95 and main["citation_errors"]==0,
           "retention":all(summaries[t]["main"]["top5"] and summaries[t]["main"]["initial_hit"] for t in retained) and main["top1"]>=5 and main["mrr"]>=.83 and main["initial_recall"]>=b0["initial_recall"] and main["two_recall"]>=b0["two_recall"],
           "semantic_top200":sem is not None and sem[1]<=200,"two_packet_six":main["two_hit"]==6,"cli_replay":True}
    if sorted(t for membership in designs.values() for t in membership)!=sorted(seal["tasks"]): raise ValueError("design group scope mismatch")
    design_metrics={}
    for i,membership in enumerate(designs.values(),1):
        inside=[summaries[t]["main"] for t in membership]; outside=[r["main"] for t,r in summaries.items() if t not in membership]
        design_metrics[f"design_{i}"]={"tasks":len(inside),"recall":mean(r["macro_recall"] for r in inside),"mrr":mean(r["rr"] for r in inside),"recall_without_design":mean(r["macro_recall"] for r in outside),"mrr_without_design":mean(r["rr"] for r in outside)}
    result={"schema":"phase23-v12","groups":agg,"tasks":summaries,"pools":pools,"gates":gates,"macro_recall_exact":str(macro),"task02":task02,"baseline_top1_retained_top5":sum(summaries[t]["main"]["top5"] for t in retained),
            "baseline_first_hit_retained":sum(summaries[t]["main"]["initial_hit"] for t in retained),"design_metrics":design_metrics,"generation_sha256":digest(args.frozen/"freeze.json")}
    write(args.output/"summary.json",result);csv_write(args.output/"ablation.csv",groups);csv_write(args.output/"failure-funnel.csv",funnels);csv_write(args.output/"pool.csv",pools)
    write(args.output/"freeze.json",{"generation":result["generation_sha256"],"sha256":{p.name:digest(p) for p in args.output.iterdir()}})
    print(json.dumps({"main":main,"gates":gates,"pool_macro_recall":float(macro)},indent=2))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("frozen","verification","previous","audit","supplemental","annotations","designs","output"):
        p.add_argument("--"+name,type=Path,required=True)
    evaluate(p.parse_args())


if __name__=="__main__":main()
