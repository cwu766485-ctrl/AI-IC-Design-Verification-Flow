"""Correlate explicit public log identity and observed transaction progress."""
import re

from runtime.evidence.checker_trace import integer


def identity(message):
    fields = {}
    for key,pattern in {
        "opcode":r"\b(?:op|opcode)\s*[= ]\s*(0x[0-9a-f]+|\d+)",
        "engine":r"\b(?:eng|engine)\s*[= ]\s*(\d+)",
        "id":r"\b(?:txn_id|transaction_id|request_id)\s*[=:]\s*(\w+)",
    }.items():
        match = re.search(pattern,message,re.I)
        if match:
            fields[key]=match[1].lower()
    return fields


def stage(event):
    tag = (event.get("tag") or "").lower()
    if re.search(r"(?:^|_)(launch|accept|dispatch|request)(?:_|$)", tag):
        return "LAUNCH"
    if re.search(r"(?:^|_)(done|complete|response|retire|check)(?:_|$)", tag):
        return "COMPLETION"
    if re.search(r"(?:^|_)(read|write|compute|progress)(?:_|$)", tag):
        return "PROGRESS"
    return None


def trace_transaction(events, failure):
    target = identity(failure["message"])
    if not target:
        return {"status":"UNKNOWN_IDENTITY","anchors":[],"observations":[]}
    history = [e for e in events if e["start_line"] < failure["start_line"]]
    def matches(event):
        fields = identity(event["message"])
        return all(fields.get(k)==v for k,v in target.items())
    launches = [e for e in history if stage(e)=="LAUNCH" and matches(e)]
    if not launches:
        return {"status":"NO_MATCHED_LAUNCH","anchors":[],"observations":[]}
    launch=launches[-1]
    full=identity(launch["message"])
    observations=[{"stage":"LAUNCH","event_id":launch["event_id"],"time_ns":launch["time_ns"]}]
    for e in history:
        if e["start_line"]<=launch["start_line"] or not matches(e) or not stage(e):
            continue
        fields=identity(e["message"])
        if any(k in fields and fields[k]!=v for k,v in full.items()):
            continue
        observations.append({"stage":stage(e),"event_id":e["event_id"],"time_ns":e["time_ns"]})
    return {"status":"MATCHED_ID" if "id" in full else "MATCHED_LATEST_LAUNCH",
            "identity":full,"observations":observations,"failure_event_id":failure["event_id"],
            "last_observed_stage":observations[-1]["stage"],"next_stage_status":"UNKNOWN",
            "anchors":[]}


def static_mask(debug, expression, transaction):
    """Interpret a narrow, public literal-return opcode-mask function."""
    match=re.search(r"\b(\w+)\s*\(\s*\w+\.\w+\s*\)",expression)
    op=transaction.get("identity",{}).get("opcode")
    if not match or op is None:
        return None
    value=integer(op)
    if value is None:
        return None
    pattern=r"function\b[^;\n]*\b"+re.escape(match[1])+r"\s*\([^;,()]*\b(\w+)\s*\)\s*;([\s\S]*?)endfunction"
    found=[]
    for path in debug.challenge["inputs"]:
        if not path.endswith((".sv",".svh")) or path[7:] in debug.config["compile"]["rtl_files"]:
            continue
        text=debug.store.public_path(path).read_text(errors="replace")
        found.extend((path,text,m) for m in re.finditer(pattern,text))
    if len(found)!=1:
        return None
    path,text,m=found[0]
    variable=m[1]
    body=m[2].strip()
    tests=re.compile(r"if\s*\(([^()]+)\)\s*return\s+("+r"\d+'[bhd][0-9a-fA-F_]+"+r")\s*;")
    pos=0
    for test in tests.finditer(body):
        if body[pos:test.start()].strip():
            return None
        pos=test.end()
        alternatives=[]
        for clause in test[1].split("||"):
            conjunction=[]
            for term in clause.split("&&"):
                cmp=re.fullmatch(r"\s*"+re.escape(variable)+r"\s*(==|>=|<=|>|<)\s*(\d+'[bhd][0-9a-fA-F_]+)\s*",term)
                if not cmp:
                    return None
                rhs=integer(cmp[2])
                if rhs is None:
                    return None
                conjunction.append({"==":value==rhs,">=":value>=rhs,"<=":value<=rhs,">":value>rhs,"<":value<rhs}[cmp[1]])
            alternatives.append(all(conjunction))
        if any(alternatives):
            mask=integer(test[2])
            start=text.count("\n",0,m.start())+1
            end=text.count("\n",0,m.end())+1
            return mask,debug.store.add_span(path,start,end)
    return None


def masked_checker_anchors(debug, checker, transaction):
    """Map a public checker vector assembled from scalar DUT signals."""
    from runtime.evidence.checker_trace import output_ports
    anchors=[]
    roots={name.split(".",1)[0] for name in output_ports(debug.graph).values()}
    if len(roots)!=1:
        return anchors
    root=next(iter(roots))
    for expression in checker.get("guard_expressions",[]):
        match=re.search(r"\b(?:\w+\.)+(\w+)\s*&\s*\w+\s*\(",expression)
        if not match:
            continue
        mask=static_mask(debug,expression,transaction)
        if not mask:
            continue
        bindings=[]
        for path in debug.challenge["inputs"]:
            if not path.endswith((".sv",".svh")) or path[7:] in debug.config["compile"]["rtl_files"]:
                continue
            text=debug.store.public_path(path).read_text(errors="replace")
            pattern=r"assign\s+\w+\."+re.escape(match[1])+r"\s*=\s*\{([^{}]+)\}\s*;"
            for row in re.finditer(pattern,text):
                terms=[term.strip().split(".") for term in row[1].split(",")]
                if any(len(term)!=2 for term in terms) or len({term[0] for term in terms})!=1:
                    continue
                instance=terms[0][0]
                if not re.search(r"\b"+re.escape(root)+r"\s*(?:#\s*\([\s\S]*?\)\s*)?"+re.escape(instance)+r"\s*\(",text):
                    continue
                signals=[root+"."+term[1] for term in reversed(terms)]
                if any(debug.graph.nodes.get(name,{}).get("width")!=1 for name in signals):
                    continue
                start=text.count("\n",0,row.start())+1
                end=text.count("\n",0,row.end())+1
                bindings.append((signals,debug.store.add_span(path,start,end)))
        if len(bindings)!=1:
            continue
        signals,reference=bindings[0]
        for index,signal in enumerate(signals):
            if mask[0] & (1<<index):
                anchors.append({"signal":signal,"strength":1.0,"basis":"checker vector binding and public opcode mask",
                                "wrong_bits":None,"event_id":checker["event_id"],"evidence_id":checker["evidence_id"],
                                "mask_evidence_id":mask[1],"binding_evidence_id":reference,
                                "time_fs":debug.observed_failure_time_fs})
    return anchors
