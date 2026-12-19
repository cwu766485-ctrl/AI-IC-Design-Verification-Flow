"""Observed hardware events using explicit interface contracts and sampled edges."""


def handshake(wave, clocks, config):
    domain = config["domain"]
    valid, ready = config["valid"], config["ready"]
    payload = config.get("payload", [])
    reset = config.get("reset")
    reset_active = config.get("reset_active", "0")
    events = []
    stalled = None
    recovering = False
    for time in clocks.edges[domain]:
        def sample(name):
            return wave.value(name, time, before=True)
        v, r = sample(valid), sample(ready)
        data = {name: sample(name) for name in payload}
        values = [v, r] + (list(data.values()) if v == "1" else [])
        if reset and sample(reset) != ("1" if reset_active == "0" else "0"):
            stalled = None
            recovering = sample(reset) == reset_active
            continue
        unknown = any(value is None or any(c in "xz" for c in value) for value in values)
        kind = "UNKNOWN" if unknown else "TRANSFER" if (v, r) == ("1", "1") else "STALL" if v == "1" else "IDLE"
        if stalled is not None and not unknown and (v != "1" or data != stalled["payload"]):
            events.append({"type": "STABILITY_VIOLATION", "time_fs": time,
                           "domain": domain, "cycle": clocks.cycle(domain, time),
                           "signals": [valid, ready, *payload], "previous_payload": stalled["payload"],
                           "previous_time_fs": stalled["time_fs"], "payload": data})
        if kind != "IDLE":
            events.append({"type": kind, "time_fs": time, "domain": domain,
                           "cycle": clocks.cycle(domain, time), "signals": [valid, ready, *payload],
                           "valid": v, "ready": r, "payload": data})
        if recovering and kind == "TRANSFER":
            events.append({"type": "RESET_RECOVERY_TRANSFER", "time_fs": time, "domain": domain,
                           "cycle": clocks.cycle(domain, time), "signals": [valid, ready, reset]})
            recovering = False
        stalled = {"payload": data, "time_fs": time} if kind == "STALL" else None
    return events


def transitions(wave, clocks, config):
    """Record observed FSM/register/reset transitions, without inferring intent."""
    name, domain = config["signal"], config.get("domain")
    kind = config.get("event_kind", "REGISTER")
    previous = wave.value(name, wave.start_fs, before=True)
    events = []
    for time, value in wave.transitions(name):
        if previous == value:
            continue
        event_type = kind + "_TRANSITION"
        if kind == "RESET":
            active = config.get("active", "0")
            event_type = "RESET_ASSERT" if value == active else "RESET_DEASSERT" if value in {"0", "1"} else "RESET_UNKNOWN"
        events.append({"type": event_type, "time_fs": time, "domain": domain,
                       "cycle": clocks.cycle(domain, time) if domain else None,
                       "signals": [name], "before": previous, "after": value})
        previous = value
    return events


def pipeline(wave, clocks, config):
    """Track valid propagation at specified latency under a no-stall contract."""
    domain = config["domain"]
    valid_in, valid_out = config["input_valid"], config["output_valid"]
    latency = config["latency"]
    if type(latency) is not int or latency < 0:
        raise ValueError("latency must be a nonnegative integer")
    edges = clocks.edges[domain]
    events = []
    for i in range(latency, len(edges)):
        time, origin = edges[i], edges[i-latency]
        # Explicit contract is valid only across uninterrupted enabled edges.
        if any(wave.value(name, t, before=True) != "1"
               for name in config.get("enables", []) for t in edges[i-latency:i+1]):
            continue
        a = wave.value(valid_in, origin, before=True)
        b = wave.value(valid_out, time, before=True)
        kind = "PIPELINE_UNKNOWN" if a not in {"0", "1"} or b not in {"0", "1"} else "PIPELINE_LATENCY_VIOLATION" if a != b else "PIPELINE_VALID" if a == "1" else None
        if kind:
            events.append({"type": kind, "time_fs": time, "domain": domain,
                           "cycle": clocks.cycle(domain, time), "origin_time_fs": origin,
                           "signals": [valid_in, valid_out], "expected": a, "actual": b})
    return events


def fifo(wave, clocks, config):
    events = []
    for operation, flag, action, domain in (("push", "full", "OVERFLOW", config["write_domain"]),
                                            ("pop", "empty", "UNDERFLOW", config["read_domain"])):
        for time in clocks.edges[domain]:
            a = wave.value(config[operation], time, before=True)
            b = wave.value(config[flag], time, before=True)
            if a == "1":
                kind = "FIFO_" + action + "_VIOLATION" if b == "1" else "FIFO_" + operation.upper() if b == "0" else "FIFO_UNKNOWN"
                events.append({"type": kind, "domain": domain, "cycle": clocks.cycle(domain, time),
                               "time_fs": time, "signals": [config[operation], config[flag]]})
    return events


def analyze(wave, clocks, contracts):
    events = []
    for config in contracts:
        kind = config["kind"]
        if kind == "handshake":
            events.extend(handshake(wave, clocks, config))
        elif kind == "pipeline":
            events.extend(pipeline(wave, clocks, config))
        elif kind == "fifo":
            events.extend(fifo(wave, clocks, config))
        elif kind == "transition":
            events.extend(transitions(wave, clocks, config.get("transition", config)))
        else:
            raise ValueError(f"unsupported contract {kind}")
    return sorted(events, key=lambda row: (row["time_fs"], row["type"]))


def compare_sampled(failing, passing, failing_clocks, passing_clocks, domain, signals,
                    *, start_cycle=1, end_cycle=None):
    """Compare explicitly aligned public runs on confirmed domain edges."""
    first = failing_clocks.edges[domain]
    second = passing_clocks.edges[domain]
    stop = min(len(first), len(second), end_cycle or max(len(first), len(second)))
    differences = []
    for name in signals:
        for cycle in range(max(1, start_cycle), stop+1):
            a = failing.value(name, first[cycle-1], before=True)
            b = passing.value(name, second[cycle-1], before=True)
            if a is not None and b is not None and set(a) <= {"0", "1"} and set(b) <= {"0", "1"} and a != b:
                differences.append({"signal": name, "cycle": cycle, "failing": a, "passing": b})
                break
    return differences
