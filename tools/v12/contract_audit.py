"""Compare frozen synthetic contract data and synthetic hardware evidence."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime.evidence.evidence_packet import rtl_candidates
from runtime.hardware_debug import HardwareDebug
from runtime.localization.obligation_trace import promote
from runtime.phase16 import digest, read
from runtime.phase16q import query_run
from tools.phase16r_wording_probe import CASES
from tools.v12.contract_fixtures import FAMILIES
from tools.v12.contracts import enabled, parse
from tools.v12.witness import observe_contracts


CORPUS_SHA="a44cbe5c13534ad25f3e6b72cda9810f07332938939e27d6655e2ea0c55e1470"


def evaluate_text(rows):
    output=[]
    for case in rows:
        records=[r for r in parse(case["text"],"synthetic-spec") if r["family"]==case["family"]]
        exact=[r for r in records if r["scope"]["interface"]==case["scope"] and r["parse_status"]=="RESOLVED"]
        category=case["category"]
        strong=any(enabled(r) for r in exact)
        matched={"positive":strong,"opposite":any(r["modality"]=="MUST_NOT" for r in exact),
                 "permission":any(r["modality"] in {"MAY","NOT_REQUIRED"} for r in exact),
                 "exception":any(r["modality"]=="MUST" and r["exceptions"]==["cancellation_confirmed"] for r in exact),
                 "unknown":not strong}[category]
        output.append({"id":case["id"],"family":case["family"],"category":category,"split":case["split"],"matched":matched,"strong":strong,
                       "rejected":not exact,"records":len(records)})
    return output


# Independent explicit projection vocabulary. Microexamples are deliberately
# simpler than the inherited R12 witness implementations, exposing coverage gaps.
OUTPUTS={"command":"observed", "drain":"done", "startup":"accepted", "transport":"observed", "residency":"resident"}
RTL={
    "command":"assign observed = mode ? live_data : captured;",
    "drain":"assign done = finish_req && (mode || retired);",
    "startup":"assign accepted = valid && (mode || rst_n);",
    "transport":"assign observed = mode ? ~captured : captured;",
    "residency":"assign resident = !mode || done;",
}


def micro_fixture(root, family, index, specification):
    source=root/"source"; source.mkdir(parents=True)
    output=OUTPUTS[family]
    ports="clk,rst_n,start,mode,live_data,retired,finish_req,valid"
    common="module top(input logic " + ports + ", output logic " + output + ");\nlogic captured;\nalways_ff @(posedge clk) if (start) captured <= live_data;\n"
    expr=RTL[family]
    if family=="residency": expr="assign resident = !mode || retired;"
    (source/"unit.sv").write_text(common+expr+"\nendmodule\n")
    (source/"checker.sv").write_text(f"module checker;\ninitial begin\n if (dut.{output} !== 1'b1) $error(\"observed=%h\",dut.{output});\nend\nendmodule\n")
    (root/"design_spec.md").write_text(specification+"\n")
    # Capture the single-bit property at a known boundary. Indices 0–3
    # express a violation, 4–6 legal behavior, 7–9 incomplete observation.
    mode="1" if index<4 else "0"
    if index>=7: mode="x"
    outputs={"command":("0" if mode=="1" else "1" if mode=="0" else "x"),"drain":mode,
             "startup":mode,"transport":("0" if mode=="1" else "1" if mode=="0" else "x"),
             "residency":("0" if mode=="1" else "1" if mode=="0" else "x")}
    signals={"clk":"0","rst_n":"0" if family=="startup" else "1","start":"1","mode":mode,"live_data":"1","retired":"0","finish_req":"0","valid":"1","captured":"0",output:"0"}
    ids={name:f"s{i}" for i,name in enumerate(signals)}
    lines=["$timescale 1 ns $end","$scope module top $end",*[f"$var wire 1 {ids[n]} {n} $end" for n in signals],"$upscope $end","$enddefinitions $end","#0",*[v+ids[n] for n,v in signals.items()],"#5","1"+ids["clk"],"1"+ids["captured"],"#6","0"+ids["start"],"0"+ids["live_data"],"1"+ids["finish_req"],outputs[family]+ids[output],"#10","0"+ids["clk"],"#15","1"+ids["clk"],"#20","0"+ids["clk"]]
    (root/"trace.vcd").write_text("\n".join(lines)+"\n")
    (root/"failure.log").write_text(f"UVM_ERROR checker.sv(3) @ 15: env [MISMATCH] expected=0x1 observed=0x0 {output} timeout\n")
    command=["vcs","unit.sv"]
    inputs={p.relative_to(root).as_posix():digest(p) for p in root.rglob("*") if p.is_file()}
    (root/"challenge.json").write_text(json.dumps({"inputs":inputs,"commands":[command]}))
    aliases={"top."+n:"top."+n for n in signals}
    return {"compile":{"argv":command,"top":"top","rtl_files":["unit.sv"]},"signals":["top."+output],"uvm_time_unit":"ns","aliases":aliases,
            "waveform":{"path":"trace.vcd","signals":list(aliases),"domains":{"clk":{"signal":"top.clk","edge":"posedge"}}},"ranking_mode":"R11","evidence_mode":"E5","seed_limit":24}


def run_micro(root):
    rows=[]
    for family,(positive,opposite,paraphrase) in FAMILIES.items():
        for i in range(10):
            for variant,spec in [("positive","The unit must "+positive+"."),("paraphrase","Always "+paraphrase+"."),("permission","The unit may "+opposite+".")]:
                directory=root/f"{family}-{i}-{variant}"
                config=micro_fixture(directory,family,i,spec)
                expected = i<4 and variant!="permission"
                obj=HardwareDebug(directory,config)
                base=obj.ranking
                contracts,events,audit=observe_contracts(obj,base)
                ranking,selected=promote(base,events)
                obj.ranking=ranking
                obj.candidates=[x for x in obj.candidates if x["kind"]!="RTL"]+rtl_candidates(obj.store,ranking[:200])
                obj.init_delivery_state()
                delivery=query_run(obj)
                rows.append({"family":family,"case":i,"variant":variant,"truth":"VIOLATION" if expected else "LEGAL" if i<7 else "INSUFFICIENT",
                    "expected_promotion":expected,"bound":any(c["binding_status"]=="BOUND" for c in contracts),"parsed":any(enabled(c) for c in contracts),
                    "promoted":bool(selected),"support_count":len(selected),"support_sha256":hashlib.sha256(json.dumps(selected,sort_keys=True).encode()).hexdigest(),
                    "citation_errors":sum(q["citation_failures"] for q in delivery["queries"]),"projection":audit["status"]})
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--corpus",type=Path,required=True);p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    if digest(args.corpus)!=CORPUS_SHA:raise ValueError("contract corpus changed")
    rows=read(args.corpus)
    if len(rows)!=300 or len({r["id"] for r in rows})!=300 or {r["template_family"] for r in rows if r["split"]=="challenge"}&{r["template_family"] for r in rows if r["split"]=="development"}: raise ValueError("invalid template grouping")
    texts=evaluate_text(rows)
    legacy=[{"family":family,"variant":variant,"activation":any(enabled(r) and r["family"]==family for r in parse(text))}
            for family,_,_,*phrases in CASES for variant,text in zip(("positive","paraphrase","contrary"),phrases,strict=True)]
    args.output.mkdir(mode=0o700)
    summary={"corpus_sha256":CORPUS_SHA,"legacy":legacy,"texts":texts,"challenge":{},"micro":[]}
    for c in ("positive","opposite","permission","exception","unknown"):
        subset=[r for r in texts if r["split"]=="challenge" and r["category"]==c]
        summary["challenge"][c]={"count":len(subset),"matched":sum(r["matched"] for r in subset),"strong":sum(r["strong"] for r in subset),"rejected":sum(r["rejected"] for r in subset),"per_family":{f:sum(r["matched"] for r in subset if r["family"]==f) for f in FAMILIES}}
    (args.output/"wording.json").write_text(json.dumps(summary,indent=2))
    with TemporaryDirectory(prefix="v12-contract-micro-") as tmp:
        summary["micro"]=run_micro(Path(tmp))
    (args.output/"summary.json").write_text(json.dumps(summary,indent=2))
    print(json.dumps({"challenge":summary["challenge"],"micro_count":len(summary["micro"])},indent=2))


if __name__=="__main__": main()
