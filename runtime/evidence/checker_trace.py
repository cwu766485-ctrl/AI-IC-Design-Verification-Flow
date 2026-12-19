"""Conservative extraction from sealed public checker source and failure logs."""
import re

LITERAL = r"[0-9]+\s*'[bBdDhH][0-9a-fA-FxXzZ?_]+"
TOKEN = r"[^\s,;()\]]+"


def integer(text, base=10):
    """Parse one complete known literal, respecting explicit SV width."""
    text = text.strip()
    match = re.fullmatch(r"(\d+)\s*'([bBdDhH])([0-9a-fA-FxXzZ?_]+)", text)
    width = None
    if match:
        width = int(match[1])
        if not 1 <= width <= 65536:
            return None
        base = {"b": 2, "d": 10, "h": 16}[match[2].lower()]
        text = match[3]
    elif text.lower().startswith("0x"):
        base, text = 16, text[2:]
    digits = {2:"01", 10:"0123456789", 16:"0123456789abcdefABCDEF"}[base]
    if not re.fullmatch(f"[{digits}]+(?:_+[{digits}]+)*", text):
        return None
    value = int(text.replace("_", ""), base)
    return value if width is None else value & ((1 << width) - 1)


def single_field(pattern, message):
    values = re.findall(pattern, message, re.I)
    return values[0] if len(values) == 1 else None


def guards(text):
    """Extract balanced control expressions in a bounded checker excerpt."""
    for match in re.finditer(r"\b(if|while)\s*\(", text):
        depth = 1
        for end in range(match.end(), len(text)):
            depth += (text[end] == "(") - (text[end] == ")")
            if depth == 0:
                yield match[1], text[match.end():end], match.start(), end + 1
                break


def output_ports(graph):
    return {name.rsplit(".", 1)[-1]: name for name, row in graph.nodes.items()
            if row.get("direction") == "Out" and name.count(".") == 1 and not name.startswith(".")}


def bindings(text, ports):
    return {local: ports[port] for port, local in re.findall(
        r"\.([A-Za-z_]\w*)\s*\(\s*([A-Za-z_]\w*)\s*\)", text) if port in ports}


def comparison_values(message, context, expression):
    """Known values only. Bare hex requires an explicit public printf format."""
    expected = single_field(r"\bexpected\s*=?\s*(" + TOKEN + ")", message)
    actual = single_field(r"(?:\b(?:actual|observed|got)\s*=?\s*|\]\s*=\s*)(" + TOKEN + ")", message)
    if expected is not None and actual is not None and (expected.lower().startswith("0x") or actual.lower().startswith("0x")):
        a, b = integer(expected), integer(actual)
        if a is None or b is None:
            return a, b, None
        bits = a ^ b
        masks = re.findall(r"\bstrb\s+(" + TOKEN + ")", message, re.I)
        if masks:
            if len(masks) != 1 or not re.fullmatch(r"[01]+", masks[0]):
                return a, b, None
            bits &= sum(255 << (8*i) for i,c in enumerate(reversed(masks[0])) if c == "1")
        return a, b, bits
    match = re.search(r"\b(\w+)\s*(?:!==|!=)\s*\(?\s*(" + LITERAL + r")(?:\s*\+\s*(\w+))?", expression)
    if not match:
        return None, None, None
    a = integer(match[2])
    if a is None:
        return None, None, None
    if match[3]:
        # Map the decimal printf argument to its named log field.
        fmt = re.search(r'"([^"]+)"\s*,\s*([^;\n]+)', context)
        if not fmt:
            return None, None, None
        formats = re.findall(r"(\w+)=%(?:0?\d*)[dhx]", fmt[1])
        args = [arg.strip().rstrip(")") for arg in fmt[2].split(",")]
        variables = dict(zip(args, formats))
        field = variables.get(match[3])
        index = single_field(r"\b" + re.escape(field) + r"=(" + TOKEN + ")", message) if field else None
        if not index:
            return None, None, None
        number = integer(index)
        if number is None:
            return None, None, None
        a += number
    observed = single_field(r"\b(?:observed|actual|got)=("+TOKEN+")", message)
    b = integer(observed, 16) if observed and re.search(r"(?:observed|actual|got)=%\d*[hx]", context) else None
    return a, b, a ^ b if a is not None and b is not None else None


def checker_trace(debug):
    failure = debug.failure
    source, line = failure.get("source"), failure.get("line")
    paths = [p for p in debug.challenge["inputs"] if source and (p == source or p.endswith("/"+source))]
    if len(paths) != 1 or not line:
        return {"status": "NO_CHECKER_SOURCE", "anchors": [], "expected": None, "actual": None, "xor_mask": None, "event_id": failure["event_id"]}
    path = paths[0]
    text = debug.store.public_path(path).read_text(errors="replace")
    lines = text.splitlines()
    if not 1 <= line <= len(lines):
        return {"status": "NO_CHECKER_SOURCE", "anchors": [], "expected": None, "actual": None, "xor_mask": None, "event_id": failure["event_id"]}
    start = max(1, line - 40)
    context = "\n".join(lines[start-1:min(len(lines), line+3)])
    prefix = "\n".join(lines[start-1:line])
    controls = list(guards(prefix))
    ports = output_ports(debug.graph)
    bound = bindings(text, ports)
    binding_refs = {}
    # Included checker tasks may have their DUT connections in another sealed
    # testbench file. Only exact same-name named-port bindings are accepted.
    for name in debug.challenge["inputs"]:
        if not name.endswith((".sv", ".svh")) or name[7:] in debug.config["compile"]["rtl_files"]:
            continue
        body = debug.store.public_path(name).read_text(errors="replace")
        for local, port in bindings(body, ports).items():
            if local not in bound:
                bound[local] = port
                port_name = port.rsplit(".", 1)[-1]
                match = re.search(r"\."+re.escape(port_name)+r"\s*\(\s*"+re.escape(local)+r"\s*\)",body)
                if match:
                    first = body.count("\n",0,match.start())+1
                    last = body.count("\n",0,match.end())+1
                    binding_refs[port] = debug.store.add_span(name,first,last)
            elif bound[local] != port:
                bound[local] = None
    nearby = [g for g in controls if prefix.count("\n",g[2]) <= 8]
    candidates = {}
    direct_expression = nearby[-1][1] if nearby else ""
    for kind, expression, _, _ in nearby[-1:]:
        for name in re.findall(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", expression):
            leaf = name.rsplit(".",1)[-1]
            signal = bound.get(leaf) or (ports.get(leaf) if "." in name else None)
            if signal:
                candidates[signal] = (1.0, "checker predicate", expression)
    # Follow a checker-local flag assignment to a preceding enclosing predicate.
    # A lexical association remains weaker than a directly observed DUT port.
    for local in set(re.findall(r"\b[A-Za-z_]\w*\b",direct_expression)):
        assignment = list(re.finditer(r"\b"+re.escape(local)+r"(?:\[[^\]]+\])?\s*=\s*1'b1\b", prefix))
        if not assignment:
            continue
        for _, expression, pos, end in controls:
            if end >= assignment[-1].start() or prefix.count("\n",end,assignment[-1].start()) > 24:
                continue
            if not re.search(r"\b"+re.escape(local)+r"\b",expression):
                continue
            for leaf in re.findall(r"\b[A-Za-z_]\w*\b",expression):
                signal = bound.get(leaf)
                if signal:
                    candidates.setdefault(signal, (0.75,"checker-local completion association",expression))
    expected, actual, bits = comparison_values(failure["message"], context, direct_expression)
    identifier = debug.store.add_span(path,start,min(len(lines),line+3))
    anchors = []
    for signal,(strength,basis,expression) in sorted(candidates.items()):
        # Mask narrowing is only valid for a direct single-signal comparison.
        selected = bits if len(candidates)==1 and re.fullmatch(
            r"\s*\w+\s*(?:!==|!=)\s*\(?\s*"+LITERAL+r"(?:\s*\+\s*\w+)?\s*\)?\s*", expression) else None
        anchors.append({"signal":signal,"strength":strength,"basis":basis,"wrong_bits":selected,
                        "binding_evidence_id":binding_refs.get(signal),
                        "event_id":failure["event_id"],"evidence_id":identifier,
                        "time_fs":debug.observed_failure_time_fs})
    for anchor in anchors:
        if anchor["binding_evidence_id"] is None:
            del anchor["binding_evidence_id"]
    return {"status":"MAPPED" if anchors else "UNMAPPED","guard_expressions":[g[1] for g in nearby if g[0]=="while"],"evidence_id":identifier,
            "event_id":failure["event_id"],"expected":expected,"actual":actual,"xor_mask":bits,
            "anchors":anchors}
