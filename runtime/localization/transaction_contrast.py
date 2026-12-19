"""R11 public contract evidence, stable promotion and conservative fallback."""
from collections import Counter

from runtime.localization.contrast_ranking import rerank, key
from runtime.localization.fault_seeds import resolve_signal
from runtime.waveform.anomaly import known
from runtime.waveform.observability import projection_requirements, sample_audit

POLICY = {"ranking_mode":"R11","evidence_mode":"E1","seed_limit":24,"dynamic_control":True}
MODES = {"R11", "R11_local", "R11_contrast", "single_temporal"}


def handshake_windows(wave, clocks, contract, cutoff):
    """One independent stability obligation per stalled transfer.

    A completed accepted beat with known stable values is a public pass of
    this obligation only. Reset, unknown samples or incomplete beats abort it.
    """
    domain=contract["domain"]
    if clocks.uncertain.get(domain):
        return []
    windows=[]
    active=None
    epoch=0
    reset=contract.get("reset")
    for time in clocks.edges.get(domain,()):
        if cutoff is not None and time>cutoff:
            break
        def sample(name):
            return wave.value(name,time,before=True)
        if reset and sample(reset)!=("1" if contract.get("reset_active","0")=="0" else "0"):
            epoch+=1
            active=None
            continue
        valid,ready=sample(contract["valid"]),sample(contract["ready"])
        payload=tuple(sample(name) for name in contract.get("payload",[]))
        if not known(valid) or not known(ready) or (valid=="1" and not all(map(known,payload))):
            active=None
            epoch+=1
            continue
        if active:
            if valid!="1" or payload!=active["payload"]:
                windows.append({**active,"end":time,"outcome":"FAIL_PUBLIC"})
                active=None
            elif ready=="1":
                windows.append({**active,"end":time,"outcome":"PASS_PUBLIC"})
                active=None
        elif valid=="1" and ready=="0":
            active={"start":time,"payload":payload,"epoch":epoch}
    return windows


def sampled_driver(debug, signal, domain, first, second):
    """Return one exact whole-register nonblocking write and its known guard."""
    drivers=debug.slicer.assignments.get(signal,[])
    if len(drivers)!=1:
        return None
    assignment,selection=drivers[0]
    if selection is not None or not assignment["sequential"] or not assignment["nonblocking"]:
        return None
    edge,mapped,uncertainty,before=debug.slicer.trigger(assignment,second,True)
    if edge!=first or mapped!=domain or uncertainty or not before:
        return None
    if not known(debug.slicer.value(signal,None,first,True)) or not known(debug.slicer.value(signal,None,second,True)):
        return None
    if any(not known(debug.slicer.evaluate(g["expression"],first,before=True)) for g in assignment["guards"]):
        return None
    for guard in assignment["guards"]:
        for name,select in guard["reads"]:
            if debug.slicer.value(name,select,first,True)!=debug.slicer.value(name,select,first,False):
                return None
    active=debug.slicer.assignment_active(assignment,first,True)
    if active is None or not assignment["source"]:
        return None
    return assignment,active


def collect(debug, checker):
    """Construct eligible records only from an exactly bound, sampled obligation."""
    _,_,protocols,contracts=projection_requirements(debug.config)
    audit={"sample_counts":sample_audit(debug.wave,debug.clocks,protocols,contracts,debug.observed_failure_time_fs),
           "gap_counts":Counter(),"witnesses":[],"events":[],"projection_status":"UNCHANGED",
           "supplemental_simulation":"NOT_RUN"}
    witnesses,events=audit["witnesses"],audit["events"]
    gaps=audit["gap_counts"]
    if not debug.wave:
        gaps["NO_WAVEFORM"]+=1
        return audit
    # Checker direct binding is essential to prove the same failure. A lexical
    # association or a status-vector inference alone cannot prove this.
    direct={a["signal"]:a for a in checker.get("anchors",[]) if a["basis"]=="checker predicate"}
    at=debug.observed_failure_time_fs
    pool={key(row) for row in debug.ranking_suite["R5"]}
    for index,c in enumerate(contracts):
        if c["kind"]!="update":
            gaps["UNSUPPORTED_LOCAL_CONTRACT"]+=1
            continue
        signal=resolve_signal(debug.graph,debug.aliases,c["signal"])
        if signal not in direct:
            gaps["UNBOUND_LOCAL_CONTRACT"]+=1
            continue
        # The explicit independent contract must be sealed, and match the
        # first public error at its sampled observation edge.
        rows=[row for row in debug.contract_violations if row["contract_category"]=="anomaly"
              and row["contract_index"]==index and row["time_fs"]==at
              and row["type"] in {"MISSING_UPDATE_VIOLATION","UNEXPECTED_UPDATE_VIOLATION"}]
        if len(rows)!=1:
            gaps["NO_MATCHED_LOCAL_VIOLATION"]+=1
            continue
        domain=c["domain"]
        prior=debug.clocks.last_edge(domain,at,before=True)
        driver=sampled_driver(debug,signal,domain,prior,at) if prior is not None else None
        if driver is None or key(driver[0]["source"]) not in pool:
            gaps["LOCAL_DRIVER_UNPROVEN"]+=1
            continue
        assignment,active=driver
        source=debug.config["anomaly_contracts"][index]["evidence"]
        if source["path"].removeprefix("source/") in debug.config["compile"]["rtl_files"]:
            gaps["CONTRACT_NOT_INDEPENDENT"]+=1
            continue
        if not active and rows[0]["type"]!="MISSING_UPDATE_VIOLATION":
            gaps["WRITE_NOT_PROVEN"]+=1
            continue
        reference=debug.store.add_span(source["path"],source["start_line"],source["end_line"])
        sample_refs=[]
        for name in (c["signal"],c.get("enable"),c.get("reset"),c.get("source")):
            if not name:
                continue
            for time in (prior,at):
                span=debug.wave.citation(name,time,before=True)
                if span is not None:
                    sample_refs.append(debug.store.add_span(debug.config["waveform"]["path"],*span))
        if not sample_refs:
            gaps["NO_EXACT_WAVE_REFERENCE"]+=1
            continue
        uid=debug.failure["event_id"]
        witness={"uid":uid,"outcome":"FAIL_PUBLIC","validated":True,"obligation":reference,
                 "context":f"{signal}:{domain}:update","evidence_id":uid}
        witnesses.append(witness)
        events.append({**assignment["source"],"role":"WRITE" if active else "MISSING_UPDATE",
                       "failure_id":uid,"evidence_id":reference,"local_contract_ref":reference,
                       "preconditions_proved":True,"required_update_ref":reference,"local_violation":True,
                       "binding_ok":True,"timing_ok":True,"known":True,"path_ok":True,"epoch_ok":True,
                       "obligation_ok":True,"occurrence":{uid:True},"domain":domain,"signal":signal,
                       "write_time_fs":prior,"check_time_fs":at,"sample_phase":"pre_edge_to_pre_edge","wave_reference_ids":sample_refs})
        break
    # If no explicit local invariant binds the failure, try the independently
    # configured stall-stability obligation and compare distinct accepted beats.
    if not witnesses:
        for index,c in enumerate(protocols):
            if c["kind"]!="handshake":
                continue
            from runtime.waveform.observability import requirements,captured
            signals,_=requirements(c)
            if not all(captured(debug.wave,s) for s in signals):
                gaps["MISSING_CONTRACT_SIGNAL"]+=1
                continue
            windows=handshake_windows(debug.wave,debug.clocks,c,at)
            failed=[w for w in windows if w["outcome"]=="FAIL_PUBLIC" and w["end"]==at]
            if len(failed)!=1:
                gaps["NO_MATCHED_STALL_VIOLATION"]+=1
                continue
            target_signals=[resolve_signal(debug.graph,debug.aliases,s) for s in [c["valid"],*c.get("payload",[])]]
            targets=[s for s in target_signals if s in direct]
            if len(targets)!=1:
                gaps["UNBOUND_STALL_VIOLATION"]+=1
                continue
            failure=failed[0]
            # A stall must be checked using the exact adjacent clock edge;
            # a multi-cycle change cannot be attributed to one driver.
            domain=c["domain"]
            prior=debug.clocks.last_edge(domain,at,before=True)
            driver=sampled_driver(debug,targets[0],domain,prior,at) if prior==failure["start"] else None
            if driver is None or key(driver[0]["source"]) not in pool or not driver[0]["guards"]:
                gaps["STALL_DRIVER_UNPROVEN"]+=1
                continue
            # Interface stability pass is limited to this obligation. It is
            # not a general data-correctness or transaction-completion claim.
            passing=[w for w in windows if w["outcome"]=="PASS_PUBLIC" and w["end"]<failure["start"]
                     and w["epoch"]==failure["epoch"] and debug.clocks.last_edge(domain,w["end"],before=True)==w["start"]][-4:]
            if len(passing)<2:
                gaps["TOO_FEW_COMPARABLE_PASSES"]+=1
                continue
            # Sampling the same unique guard in all windows is an independent
            # behavior feature, not the checker pass/fail label.
            assignment,active=driver
            if not active:
                gaps["FAIL_WRITE_NOT_OBSERVED"]+=1
                continue
            ref=direct[targets[0]]["evidence_id"]
            uid=debug.failure["event_id"]
            context=f"{domain}:{targets[0]}:one_cycle_stall:{failure['epoch']}"
            witnesses.append({"uid":uid,"outcome":"FAIL_PUBLIC","validated":True,"obligation":ref,"context":context,"evidence_id":uid})
            occurrence={uid:True}
            for window in passing:
                pass_driver=sampled_driver(debug,targets[0],domain,window["start"],window["end"])
                pid=f"stall:{index}:{window['start']}:{window['end']}"
                witnesses.append({"uid":pid,"outcome":"PASS_PUBLIC","validated":True,"obligation":ref,
                                  "context":context,"evidence_id":ref,"window":window})
                occurrence[pid]=pass_driver[1] if pass_driver and pass_driver[0]["id"]==assignment["id"] else None
            events.append({**assignment["source"],"role":"WRITE","failure_id":uid,"evidence_id":ref,
                           "binding_ok":True,"timing_ok":True,"known":True,"path_ok":True,"epoch_ok":True,
                           "obligation_ok":True,"occurrence":occurrence,"domain":domain,"signal":targets[0],
                           "write_time_fs":prior,"check_time_fs":at,"sample_phase":"pre_edge_to_pre_edge"})
            break
    if not witnesses:
        gaps["NO_VERIFIED_FAILURE_COHORT"]+=1
        if not contracts and not protocols:
            gaps["NO_PUBLIC_CONTRACT"]+=1
    return audit


def contrast_suite(debug, checker):
    suite=debug.ranking_suite
    audit=collect(debug,checker)
    pool={key(r):r for r in suite["single_temporal"]}
    result={}
    for mode,events in (
        ("R11",audit["events"]),
        ("R11_local",[e for e in audit["events"] if e.get("local_violation")]),
        ("R11_contrast",[e for e in audit["events"] if not e.get("local_violation")]),
    ):
        ranked=rerank(suite,audit["witnesses"],events)
        supported={key(row):row for row in ranked["eligible"] if row["selected"]}
        result[mode]=[]
        for i,span in enumerate(ranked["order"],1):
            row={**pool[tuple(span)],"rank":i}
            if tuple(span) in supported:
                evidence=supported[tuple(span)]
                row={**row,"ranking_features":{**row.get("ranking_features",{}),
                     "direct":float(evidence["tier"]=="LOCAL"),"trace_score":evidence["ochiai"] or 1,
                     "traces":{"contrast":{"basis":evidence["tier"],"evidence_id":evidence["evidence_id"]}}}}
            result[mode].append(row)
        audit[mode]={k:v for k,v in ranked.items() if k!="order"}
    debug.contrast_audit=audit
    return result
