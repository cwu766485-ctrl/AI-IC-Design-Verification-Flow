"""R10: fixed-pool ranking using checker, transaction and confirmed anomaly traces."""
import re
from collections import defaultdict

from runtime.evidence.checker_trace import checker_trace
from runtime.evidence.transaction_trace import trace_transaction, static_mask, masked_checker_anchors
from runtime.evidence.evidence_packet import candidate
from runtime.localization.advanced_ranking import sorted_rows
from runtime.localization.fault_seeds import resolve_signal
from runtime.localization.ranking_forensics import key
from runtime.localization.temporal_slice import TemporalSlicer
from runtime.waveform.anomaly import known

POLICY = {"ranking_mode":"R10","evidence_mode":"E4-trace","seed_limit":24,"dynamic_control":True}
TRACE_WEIGHT = 0.65
BASE_WEIGHT = 0.35
COUNTERFACTUAL_BONUS = 0.10


def mux_hypothesis(selector, left, right, observed, expected):
    """A local explanation under a single changed selector; no causal proof."""
    if selector not in {"0","1"} or not all(known(v) for v in (left,right,observed)):
        return False
    if len({len(left),len(right),len(observed)}) != 1 or expected is None:
        return False
    original, alternate = (left,right) if selector=="1" else (right,left)
    return original==observed and int(original,2)!=expected and int(alternate,2)==expected


def counterfactual(debug, anchors, checker):
    if not debug.wave or checker["expected"] is None or checker["actual"] is None:
        return []
    results=[]
    for anchor in anchors:
        signal=anchor["signal"]
        time=anchor["time_fs"]
        if time is None or signal not in debug.graph.nodes:
            continue
        drivers=debug.slicer.assignments.get(signal,[])
        if len(drivers)!=1:
            continue
        assignment,select=drivers[0]
        if select is not None or assignment["sequential"] or assignment["guards"]:
            continue
        span=assignment["source"]
        if not span or span["end_line"]-span["start_line"]>8:
            continue
        path="source/"+span["path"]
        if path not in debug.challenge["inputs"]:
            continue
        lines=debug.store.public_path(path).read_text(errors="replace").splitlines()
        source="\n".join(lines[span["start_line"]-1:span["end_line"]])
        # Simple scalar select and two same-width named branches only.
        match=re.search(r"\b"+re.escape(signal.rsplit(".",1)[-1])+r"\s*=\s*(\w+)\s*\?\s*(\w+)\s*:\s*(\w+)\s*;",source)
        if not match:
            continue
        scope=signal.rsplit(".",1)[0]
        names=[scope+"."+name for name in match.groups()]
        if any(name not in debug.graph.nodes for name in names):
            continue
        values=[debug.slicer.value(name,None,time,True) for name in names]
        observed=debug.slicer.value(signal,None,time,True)
        if not known(observed) or int(observed,2)!=checker["actual"]:
            continue
        if mux_hypothesis(*values,observed,checker["expected"]):
            results.append({"span":key(span),"selector":names[0],"time_fs":time,
                            "status":"LOCAL_HYPOTHESIS","event_id":checker["event_id"],
                            "evidence_id":debug.store.add_span(path,span["start_line"],span["end_line"])})
    return results


def trace_locations(debug, anchor):
    signal=anchor["signal"]
    time=anchor["time_fs"]
    if not debug.wave or time is None or not debug.wave.start_fs<=time<=debug.wave.end_fs:
        time=None
    base=re.sub(r"\[\d+(?::\d+)?\]$","",signal)
    if base not in debug.graph.nodes:
        return []
    mask=anchor.get("wrong_bits")
    width=debug.graph.nodes[base].get("width") or 0
    bits=[i for i in range(min(width,mask.bit_length())) if mask & (1<<i)] if mask else []
    # Limit work for wide mismatch masks; a full-vector trace is conservative.
    seeds=[f"{base}[{i}]" for i in bits] if 0<len(bits)<=8 else [signal]
    result={}
    for seed in seeds:
        sliced=debug.slicer.slice(seed,time,sample_before=time is not None,**debug.slice_limits)
        for loc in sliced["locations"]:
            kinds=set(loc["kinds"])
            factor=1.0 if kinds & {"DATA","SEQUENTIAL","CONTROL","ENABLE","RESET","HOLD","MEMORY_RAW","CONSTANT_WRITE"} else 0.45
            score=anchor["strength"]*factor/(1+loc["depth"]/2)
            if loc["arcs"] and loc["uncertain"]:
                score*=0.85
            span=key(loc)
            row={**anchor,"score":score,"depth":loc["depth"],"kinds":loc["kinds"],
                 "trace_time_fs":time,"observed_time_fs":None,"observed_time_range_fs":[loc["first_time_fs"],loc["last_time_fs"]],"uncertain":loc["uncertain"]}
            if span not in result or score>result[span]["score"]:
                result[span]=row
    return list(result.items())


def evidence_rankings(debug, *, transaction_enabled=True, checker_enabled=True):
    checker=checker_trace(debug)
    checker["check_time_fs"]=debug.observed_failure_time_fs
    tx=trace_transaction(debug.store.events,debug.failure)
    anchors=defaultdict(list)
    anchors["checker"]=list(checker["anchors"]) if checker_enabled else []
    if checker_enabled and transaction_enabled:
        anchors["checker"].extend(masked_checker_anchors(debug,checker,tx))
    if anchors["checker"]:
        checker["status"]="MAPPED"
    # When a public checker masks a status vector by opcode, specialize the
    # seed using only an explicitly interpretable public mask function.
    for anchor in anchors["checker"]:
        if not transaction_enabled or anchor.get("mask_evidence_id"):
            continue
        excerpt=debug.store.resolve(anchor["evidence_id"])["excerpt"]
        for expression in re.findall(r"while\s*\(([^\n]+)",excerpt):
            if anchor["signal"].rsplit(".",1)[-1] not in expression or "&" not in expression:
                continue
            mask=static_mask(debug,expression,tx)
            if mask:
                anchor["wrong_bits"],anchor["mask_evidence_id"]=mask
                anchor["basis"]="checker predicate with public opcode mask"
                break
    # Public lifecycle identity alone does not establish a producer write or
    # a sampling phase. Keep it available for retrieval, without blanket boosts.
    for event in debug.anomalies:
        for signal in event["signals"]:
            resolved=resolve_signal(debug.graph,debug.aliases,signal)
            if resolved:
                anchors["anomaly"].append({"signal":resolved,"strength":1.0,"basis":event["basis"],
                    "time_fs":event["time_fs"],"event_id":event.get("evidence_id",debug.failure["event_id"])})
    pool={key(r):r for r in debug.ranking_suite["R5"]}
    traces=defaultdict(dict)
    for kind,rows in anchors.items():
        for anchor in rows:
            for span,record in trace_locations(debug,anchor):
                if span in pool and record["score"]>traces[span].get(kind,{}).get("score",0):
                    traces[span][kind]=record
    hypotheses=counterfactual(debug,anchors["checker"],checker)
    hypothesis_map={tuple(h["span"]):h for h in hypotheses}
    base={key(r):r for r in debug.ranking_suite["R8"]}
    single={key(r):r for r in debug.ranking_suite["single_temporal"]}
    # Rank fusion from the previous round supplies the flat fallback. A
    # single-seed cone remains useful when independent observations are absent.
    def ranking(excluded=None):
        scores,features={},{}
        for span,row in pool.items():
            available={k:v for k,v in traces[span].items() if k!=excluded}
            support=max((r["score"] for r in available.values()),default=0)
            base_score=0.5*base[span]["score"]+0.5*single[span]["score"]
            hypothesis=hypothesis_map.get(span) if excluded not in {"counterfactual","checker"} else None
            score=BASE_WEIGHT*base_score+TRACE_WEIGHT*support if any(anchors.values()) else base_score
            scores[span]=min(1.0,score+(COUNTERFACTUAL_BONUS if hypothesis else 0))
            features[span]={**base[span]["ranking_features"],"base_score":base_score,
                            "trace_score":support,"traces":available,
                            "direct":float("anomaly" in available and available["anomaly"]["depth"]==0),
                            "counterfactual":hypothesis,
                            "trace_status":"OBSERVED_ASSOCIATION" if available else "UNKNOWN"}
        return sorted_rows(pool,scores,features)
    debug.checker_analysis=checker
    debug.transaction_analysis=tx
    debug.counterfactual_analysis=hypotheses
    debug.trace_candidates=[]
    citations={checker.get("evidence_id")} if checker_enabled else set()
    citations.update(a.get(field) for a in anchors["checker"] for field in ("mask_evidence_id","binding_evidence_id"))
    citations.discard(None)
    for identifier in sorted(citations):
        debug.trace_candidates.append(candidate("CITATION",debug.store.resolve(identifier),0.9,identifier=identifier))
    return {"R10":ranking(),**{f"R10_no_{kind}":ranking(kind) for kind in ("checker","transaction","anomaly","counterfactual")}}
