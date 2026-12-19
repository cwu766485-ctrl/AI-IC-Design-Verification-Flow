"""R12. Explain observed failures using sealed public obligations.

This module has no evaluation input. Role discovery only schedules checks.
Every promotion needs a sampled witness, an elaborated driver in the original
pool, a public failure and a spec citation. No inferred passing cohort.
"""

from collections import defaultdict
import re
from time import monotonic

from runtime.evidence.checker_trace import integer
from runtime.localization.contrast_ranking import checked_order, key
from runtime.localization.temporal_slice import TemporalSlicer
from runtime.waveform import read_vcd
from runtime.waveform.clock_mapper import ClockMapper
from runtime.waveform.observability import projection_requirements

POLICY = {"ranking_mode": "R12", "evidence_mode": "E5", "seed_limit": 24, "dynamic_control": True}
FAMILIES = ("transport", "startup", "command", "drain", "residency")
MODES = {"R12", "R12_original_projection", *("R12_without_" + family for family in FAMILIES)}


def number(bits):
    if bits and set(bits) <= {"0", "1"}:
        return int(bits, 2)


def leaf(name):
    return name.rsplit(".", 1)[-1]


def enum_constants(debug):
    """Recover case items missing from the historical graph, without editing it."""
    from pyslang import ast
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl

    root = debug.root / "source"
    manifest = CompileManifest.from_vcs(root, **debug.config["compile"])
    driver, compilation, report = compile_rtl(root, manifest)
    if report["errors"]:
        return {}
    values = {}

    def visit(node):
        if isinstance(node, ast.NamedValueExpression) and isinstance(node.symbol, ast.EnumValueSymbol):
            value = integer(str(node.symbol.value))
            width = node.symbol.type.bitWidth
            if value is not None and 0 < width <= 65536:
                values[node.symbol.hierarchicalPath] = format(value, f"0{width}b")

    compilation.getRoot().visit(visit)
    return values


class SampledSlicer(TemporalSlicer):
    """Evaluate fixed, known elaborated case constants in the side index only."""

    def value(self, signal, selection, time, before):
        if selection is None and signal in self.constants:
            return self.constants[signal]
        node = self.graph.nodes.get(signal, {})
        width = node.get("width")
        if node.get("kind") == "PARAMETER" and selection is None and width and width <= 65536:
            value = integer(node.get("value", ""))
            if value is not None:
                return format(value & ((1 << width) - 1), f"0{width}b")
        return super().value(signal, selection, time, before)


def spec_bindings(text, message, checker):
    """Require the obligation as well as the corresponding checker symptom."""

    def has(pattern):
        return re.search(pattern, text, re.I | re.S)

    def failed(pattern):
        return re.search(pattern, message, re.I)

    result = {}
    if (
        checker.get("xor_mask")
        and has(r"\bfifo\b")
        and has(r"in order")
        and has(r"without (?:data )?(?:modification|changes?)|unchanged")
    ):
        result["transport"] = has(r"\bfifo\b")
    if (
        failed(r"before|early|premature")
        and has(r"\b(?:reset|startup)\b")
        and has(r"accept\w*.{0,90}(?:retain|startup|reset)")
    ):
        result["startup"] = has(r"accept\w*.{0,90}(?:retain|startup|reset)")
    if (
        checker.get("xor_mask")
        and has(r"(?:accepted|latched|captured) (?:command )?(?:parameters|configuration)")
        and has(r"\b(?:start|launch)\b")
    ):
        result["command"] = has(r"(?:accepted|latched|captured) (?:command )?(?:parameters|configuration)")
    if (
        failed(r"complet\w*")
        and failed(r"[1-9]\d* (?:accepted )?reads?.*(?:in flight|outstanding|pending)")
        and has(r"drain.{0,80}(?:complet|done)")
    ):
        result["drain"] = has(r"drain.{0,80}(?:complet|done)")
    if (
        failed(r"timed? out|timeout")
        and has(r"(?:preserve|retain).{0,60}resident")
        and has(r"complet\w*.{0,60}requests?")
    ):
        result["residency"] = has(r"(?:preserve|retain).{0,60}resident")
    return result


def roles(debug):
    """Match only signals from the original manifest and keep instances separate."""
    groups = defaultdict(dict)
    for name in debug.aliases:
        if "." in name and name in debug.graph.nodes:
            scope, local = name.rsplit(".", 1)
            groups[scope][local] = name
    return groups


def project(debug, families, groups):
    required, domains, _, _ = projection_requirements(debug.config)
    budget = len(debug.config["waveform"].get("signals") or debug.wave.signals)
    selected = set(required)
    t = debug.observed_failure_time_fs
    # Scope selection uses the original precursor projection, never the labels.
    for signals in groups.values():
        if families & {"command", "drain"}:
            if not any(
                k in signals and debug.slicer.value(signals[k], None, t, True) == "1"
                for k in ("done", "complete", "completed")
            ):
                continue
            if "drain" in families:
                # Clock, reset, case selectors, data acceptance and all leaf
                # predicates used by the state machine in the completing scope.
                names = {
                    n
                    for k, n in signals.items()
                    if re.search(
                        r"(^|_)(clk|clock|rst\w*|reset\w*|valid|ready|write|start|done|error|code|busy|state|op|opcode|abort|fault|expired)($|_)",
                        k,
                    )
                }
                for n in signals.values():
                    if debug.graph.nodes[n].get("fsm_candidate"):
                        for a, _ in debug.slicer.assignments[n]:
                            names.update(
                                x for g in a["guards"] for x, _ in g["reads"] if x in debug.aliases
                            )
            else:
                names = set(signals.values())
        elif (
            "residency" in families
            and interfaces(signals, ("addr", "hit", "way"))
            and interfaces(signals, ("way", "valid", "ready", "line_addr"))
        ):
            names = set(signals.values())
        else:
            continue
        selected.update(debug.aliases[n] for n in names)
        for n in names:
            for a, _ in debug.slicer.assignments.get(n, ()):
                selected.update(
                    debug.aliases[x["signal"]] for x in a["clocks"] if x["signal"] in debug.aliases
                )
                selected.update(
                    debug.aliases[x]
                    for g in a["guards"]
                    for x, _ in g["reads"]
                    if x in debug.aliases and re.search(r"(?:^|_)(?:rst|reset)", leaf(x))
                )
    if not families.intersection({"command", "drain", "residency"}) or selected <= set(debug.wave.signals):
        return debug.wave, "UNCHANGED", 0
    # Never partially project an obligation or enlarge the original resource limit.
    if len(selected) > budget:
        return debug.wave, "GROUP_OVER_BUDGET", len(selected)
    wave = read_vcd(
        debug.store.public_path(debug.config["waveform"]["path"]),
        signals=sorted(selected),
        end_fs=t,
        allow_missing=True,
    )
    if wave.sha256 != debug.wave.sha256:
        raise ValueError("obligation projection input changed")
    return wave, "REPROJECTED", len(selected)


class Observation:
    def __init__(self, debug, wave, groups, refs, constants=None):
        self.debug = debug
        self.wave = wave
        self.groups = groups
        self.refs = refs
        self.check = debug.checker_analysis
        self.at = debug.observed_failure_time_fs
        _, domains, self.protocols, _ = projection_requirements(debug.config)
        self.clocks = ClockMapper(wave, domains, allow_missing=True)
        self.s = SampledSlicer(debug.graph, wave, self.clocks, debug.aliases)
        self.s.constants = constants or {}
        self.events = []
        self.pool = set(checked_order(debug.ranking_suite["R5"]))
        self.reverse = {v: k for k, v in debug.aliases.items()}

    def val(self, name, t, before=True):
        return number(self.s.value(name, None, t, before))

    def edges(self, domain):
        if any(t <= self.at for t in self.clocks.uncertain.get(domain, ())):
            return []
        return [t for t in self.clocks.edges.get(domain, ()) if t <= self.at]

    def emit(self, family, source, priority, signal, samples, **details):
        if not source or key(source) not in self.pool:
            return
        refs = []
        for name, t, before in samples:
            if t > self.at or self.val(name, t, before) is None:
                return
            actual = self.debug.aliases.get(name, name)
            span = self.wave.citation(actual, t, before=before)
            if not span:
                return
            ref = self.debug.store.register_reference(
                {
                    "path": self.debug.config["waveform"]["path"],
                    "sha256": self.wave.sha256,
                    "start_line": span[0],
                    "end_line": span[1],
                }
            )
            refs.append(
                {
                    "id": ref,
                    "lines": list(span),
                    "name": name,
                    "time_fs": t,
                    "before": before,
                    "value": self.val(name, t, before),
                }
            )
        if not refs:
            return
        self.events.append(
            {
                **source,
                "signal": signal,
                "family": family,
                "priority": priority,
                "basis": "blocking explanation" if family == "residency" else "public obligation",
                "evidence_id": self.refs[family],
                "event_id": self.debug.failure["event_id"],
                "checker_id": self.check.get("evidence_id"),
                "samples": refs,
                **details,
            }
        )

    def accepted(self, c):
        """Known accepts in the current reset epoch, rejecting holes after release."""
        rows = []
        if not c.get("reset") or c.get("reset_active", "0") not in ("0", "1"):
            return None
        inactive = 1 - int(c.get("reset_active", "0"))
        reset_seen = False
        for t in self.edges(c["domain"]):
            reset = self.val(c["reset"], t)
            if reset == 1 - inactive:
                rows = []
                reset_seen = True
                continue
            valid, ready = self.val(c["valid"], t), self.val(c["ready"], t)
            if reset != inactive or valid is None or (valid and ready is None):
                if reset_seen:
                    return None
                continue
            if valid and ready:
                rows.append(t)
        return rows if reset_seen else None

    def transport(self):
        anchors = [
            a
            for a in self.check["anchors"]
            if a.get("basis") == "checker predicate" and a.get("wrong_bits")
        ]
        if len(anchors) != 1:
            return
        out = anchors[0]["signal"]
        channels = {
            self.reverse[c["payload"][0]]: c
            for c in self.protocols
            if c["kind"] == "handshake"
            and len(c.get("payload", [])) == 1
            and c["payload"][0] in self.reverse
        }
        if out not in channels or self.val(out, self.at) != self.check["actual"]:
            return
        reads = self.accepted(channels[out])
        if not reads or reads[-1] != self.at:
            return
        drivers = self.s.assignments[out]
        if len(drivers) != 1 or drivers[0][0]["sequential"] or drivers[0][0]["guards"]:
            return
        reader = drivers[0][0]
        memory_reads = [(n, sel) for n, sel in reader["reads"] if self.s.graph.nodes[n]["kind"] == "MEMORY"]
        if len(memory_reads) != 1:
            return
        memory, read_sel = memory_reads[0]
        if len(self.s.assignments[memory]) != 1:
            return
        writer, write_sel = self.s.assignments[memory][0]
        if not writer["nonblocking"] or len(writer["reads"]) != 1:
            return
        inp = writer["reads"][0][0]
        if inp not in channels or inp == out:
            return
        wc = channels[inp]
        writes = self.accepted(wc)
        if not writes or len(writes) < len(reads):
            return
        tw = writes[len(reads) - 1]
        if tw >= self.at or self.val(inp, tw) != self.check["expected"]:
            return
        for channel in (wc, channels[out]):
            reset = channel["reset"]
            inactive = 1 - int(channel.get("reset_active", "0"))
            if self.val(reset, tw) != inactive or any(
                number(v) != inactive for _, v in self.wave.transitions(reset, tw, self.at)
            ):
                return

        def slot(sel, t):
            expr = (sel or {}).get("index_expression")
            return number(self.s.evaluate(expr, t))

        index = slot(read_sel, self.at)
        if index is None or slot(write_sel, tw) != index:
            return
        # Follow write and read clocks separately. Exclude any later overwrite,
        # unaccounted write, reset, ambiguous trigger or simultaneous collision.
        for t in self.edges(wc["domain"]):
            if t < tw:
                continue
            active = self.s.assignment_active(writer, t)
            if (
                active is None
                or active != (t in writes)
                or self.s.trigger(writer, t, False) != (t, wc["domain"], None, True)
            ):
                return
            if active and t > tw and slot(write_sel, t) in (None, index):
                return
        if self.s.graph.nodes[inp]["width"] != self.s.graph.nodes[out]["width"]:
            return
        if not self._transparent_read(reader, memory, out) or not self._changed_word(writer, inp, tw):
            return
        samples = [(inp, tw, True), (out, self.at, True)]
        for cfg, t, sel in ((wc, tw, write_sel), (channels[out], self.at, read_sel)):
            samples.extend((cfg[k], t, True) for k in ("valid", "ready", "reset"))
            expr = sel["index_expression"]
            if "signal" not in expr:
                return
            samples.append((expr["signal"], t, True))
        self.emit(
            "transport",
            writer["source"],
            0,
            memory,
            samples,
            slot=index,
            wrong_bits=self.check["xor_mask"],
            accepted_index=len(reads) - 1,
            domains=[wc["domain"], channels[out]["domain"]],
            trace_time_fs=tw,
        )

    def source_text(self, a):
        span = a["source"]
        if not span:
            return ""
        path = "source/" + span["path"]
        if path not in self.debug.challenge["inputs"]:
            return ""
        return self.debug.store.resolve(
            self.debug.store.add_span(path, span["start_line"], span["end_line"])
        )["excerpt"]

    def _transparent_read(self, a, memory, out):
        return re.search(
            r"\b"
            + re.escape(leaf(out))
            + r"\s*=\s*"
            + re.escape(leaf(memory))
            + r"\s*\[[\w\s:+\-\[\]]+\]\s*;",
            self.source_text(a),
        )

    def _changed_word(self, a, inp, t):
        """Only a fully known single-operand transform is locally replayable."""
        match = re.search(
            r"<=\s*" + re.escape(leaf(inp)) + r"\s*([\^+\-])\s*([\w']+)\s*;", self.source_text(a)
        )
        if not match:
            return False
        value = integer(match[2])
        if value is None:
            return False
        x = self.val(inp, t)
        width = self.s.graph.nodes[inp]["width"]
        output = {"^": x ^ value, "+": x + value, "-": x - value}[match[1]] & ((1 << width) - 1)
        return output == self.check["actual"] and x ^ output == self.check["xor_mask"] != 0

    def startup(self):
        direct = {a["signal"] for a in self.check["anchors"] if a["basis"] == "checker predicate"}
        for c in self.protocols:
            if c["kind"] != "handshake" or self.reverse.get(c["ready"]) not in direct:
                continue
            if self.at not in (self.accepted(c) or []):
                continue
            output = self.reverse[c["ready"]]
            drivers = [e for e in self.s.incoming[output] if e["kind"] == "PORT"]
            if len(drivers) != 1:
                continue
            port = drivers[0]
            ready = port["source"]
            if self.val(ready, self.at) != 1:
                continue
            # The external ready port forwards a child ready while that child's
            # state is held on its reset branch at the acceptance edge.
            for a, _ in self.s.assignments[ready]:
                for name, _ in a["reads"]:
                    for driver, _ in self.s.assignments[name]:
                        if (
                            not driver["nonblocking"]
                            or self.s.assignment_active(driver, self.at) is not True
                        ):
                            continue
                        if self.s.trigger(driver, self.at, False) != (self.at, c["domain"], None, True):
                            continue
                        for guard in driver["guards"]:
                            if not guard["polarity"] or len(guard["reads"]) != 1:
                                continue
                            reset = guard["reads"][0][0]
                            if not re.search(r"(?:^|_)(?:rst|reset)", leaf(reset), re.I):
                                continue
                            if not any(
                                x["signal"] == reset
                                and self.val(reset, self.at) == int(x["edge"] == "PosEdge")
                                for x in driver["clocks"]
                            ):
                                continue
                            self.emit(
                                "startup",
                                port["location"],
                                0,
                                ready,
                                [
                                    (n, self.at, True)
                                    for n in (c["valid"], c["ready"], c["reset"], ready, reset, name)
                                ],
                                domain=c["domain"],
                                trace_time_fs=self.at,
                            )

    def completions(self):
        if len(self.clocks.domains) != 1:
            return
        domain = next(iter(self.clocks.domains))
        edges = self.edges(domain)
        if len(edges) < 3 or edges[-1] != self.at:
            return
        matches = []
        for scope, sig in self.groups.items():
            for term in ("done", "completed", "complete"):
                if (
                    term not in sig
                    or self.val(sig[term], self.at) != 1
                    or self.val(sig[term], edges[-2]) != 0
                ):
                    continue
                if self.val(sig[term], edges[-2], False) != 1:
                    continue
                matches.append((scope, sig, sig[term]))
        if len(matches) == 1:
            yield *matches[0], domain, edges

    def command(self):
        # Match the checked address AND data to an actual acknowledged write.
        message = self.debug.failure["message"]
        addresses = re.findall(r"\[\s*(0x[\da-fA-F_]+)\s*\]\s*=", message)
        if len(addresses) != 1:
            return
        for scope, sig, done, domain, edges in self.completions():
            if "start" not in sig or "busy" not in sig:
                continue
            starts = [j for j, t in enumerate(edges) if self.val(sig["start"], t) == 1]
            if not starts:
                continue
            launch = edges[starts[-1]]
            active = edges[starts[-1] + 1 : -1]
            if (
                not active
                or self.val(sig["busy"], launch) != 0
                or any(self.val(sig["busy"], t) != 1 or self.val(sig["start"], t) != 0 for t in active)
            ):
                continue
            matches = []
            for prefix in interfaces(sig, ("valid", "ready", "addr", "write", "wdata")):
                bundle = [sig[prefix + field] for field in ("valid", "ready", "write", "addr", "wdata")]
                for t in active:
                    if [self.val(n, t) for n in bundle] == [
                        1,
                        1,
                        1,
                        integer(addresses[0]),
                        self.check["actual"],
                    ]:
                        matches.append((t, bundle))
            if len(matches) != 1:
                continue
            write, bundle = matches[0]
            # An equality decoder wired directly to a launch parameter must
            # make the same decision as it did at acceptance. Require the
            # latched alternative and live input to disagree on an active guard.
            for state in sig.values():
                if not self.s.graph.nodes[state].get("fsm_candidate"):
                    continue
                for a, _ in self.s.assignments[state]:
                    if not a["nonblocking"] or not a["guards"]:
                        continue
                    for g in a["guards"]:
                        pred = (g["expression"] or {}).get("signal")
                        if not pred or pred not in self.debug.aliases:
                            continue
                        decoder = self.s.graph.nodes[pred]
                        if not decoder.get("source"):
                            continue
                        # A simple same-scope, single-bit net declaration only.
                        pattern = (
                            r"\bwire\s+"
                            + re.escape(leaf(pred))
                            + r"\s*=\s*\(\s*(\w+)\s*==\s*(\w+)\s*\)\s*;"
                        )
                        match = re.search(pattern, self.source_text(decoder).split("//")[0])
                        if not match or match[1] not in sig:
                            continue
                        param = sig[match[1]]
                        if self.s.graph.nodes[param].get("direction") != "In":
                            continue
                        constant = self.val(scope + "." + match[2], launch)
                        captured = self.val(param, launch)
                        # Only a value explicitly printed by the public checker
                        # qualifies as a launch parameter (not a status input).
                        fields = re.findall(r"\b" + re.escape(match[1]) + r"\s*=\s*([^\s,;]+)", message)
                        if (
                            constant is None
                            or captured is None
                            or len(fields) != 1
                            or integer(fields[0]) != captured
                        ):
                            continue
                        for t in active:
                            if t >= write:
                                break
                            current = self.val(param, t)
                            if current is None or (current == constant) == (captured == constant):
                                continue
                            if self.val(pred, launch) != int(captured == constant) or self.val(
                                pred, t
                            ) != int(current == constant):
                                continue
                            if self.s.assignment_active(a, t) is not True or self.s.trigger(
                                a, t, False
                            ) != (t, domain, None, True):
                                continue
                            before, after = self.val(state, t), self.val(state, t, False)
                            if (
                                None in (before, after)
                                or before == after
                                or len(a["reads"]) != 1
                                or self.val(a["reads"][0][0], t) != after
                            ):
                                continue
                            # A path must lead from this FSM to the write data
                            # or its enable in the very same instance.
                            if not any(
                                e["source"] == state
                                for n in (bundle[0], bundle[2], bundle[4])
                                for e in self.s.incoming[n]
                            ):
                                continue
                            samples = [(n, write, True) for n in bundle] + [
                                (n, launch, True) for n in (sig["start"], param, pred)
                            ]
                            samples.extend(
                                [
                                    (param, t, True),
                                    (pred, t, True),
                                    (state, t, True),
                                    (state, t, False),
                                    (done, self.at, True),
                                ]
                            )
                            self.emit(
                                "command",
                                g["source"],
                                0,
                                pred,
                                samples,
                                trace_time_fs=t,
                                domain=domain,
                                launch_fs=launch,
                                write_fs=write,
                            )
                            self.emit(
                                "command", a["source"], 1, state, samples, trace_time_fs=t, domain=domain
                            )
                            break

    def drain(self):
        # A public checker reports outstanding accepted reads. Reconstruct
        # the last unreturned read at the same producer, including its address
        # channel's fault and transition into the completion state.
        for scope, sig, done, domain, edges in self.completions():
            terminal = edges[-2]
            for prefix in interfaces(sig, ("valid", "ready", "write")):
                responses = [
                    sig[prefix + k] for k in ("rsp_valid", "response_valid", "rvalid") if prefix + k in sig
                ]
                if len(responses) != 1:
                    continue
                response = responses[0]
                valid, ready, write = [sig[prefix + k] for k in ("valid", "ready", "write")]
                # Bound the search to this accepted command and rule out a
                # subsequent reset or a response on the checker edge itself.
                if "start" not in sig or "busy" not in sig:
                    continue
                starts = [j for j, t in enumerate(edges) if self.val(sig["start"], t) == 1]
                if not starts:
                    continue
                if self.val(sig["busy"], edges[starts[-1]]) != 0:
                    continue
                window = edges[starts[-1] + 1 :]
                if any(
                    self.val(sig["busy"], t) != 1 or self.val(sig["start"], t) != 0 for t in window[:-1]
                ):
                    continue
                accepted = [
                    t for t in window[:-2] if [self.val(n, t) for n in (valid, ready, write)] == [1, 1, 0]
                ]
                if not accepted:
                    continue
                t = accepted[-1]
                tail = window[window.index(t) :]
                if any(self.val(response, x) != 0 for x in tail):
                    continue
                for state in sig.values():
                    if not self.s.graph.nodes[state].get("fsm_candidate"):
                        continue
                    entry = self.val(state, t, False)
                    if entry is None or entry == self.val(state, t) or self.val(state, terminal) != entry:
                        continue
                    if any(self.val(state, x) != entry for x in tail[1:-1]):
                        continue
                    entries = [
                        a
                        for a, _ in self.s.assignments[state]
                        if a["nonblocking"]
                        and self.s.assignment_active(a, t) is True
                        and self.s.trigger(a, t, False) == (t, domain, None, True)
                        and len(a["reads"]) == 1
                        and self.val(a["reads"][0][0], t) == entry
                    ]
                    if len(entries) != 1:
                        continue
                    a = entries[0]
                    guards = [(g, n) for g in a["guards"] for n, _ in g["reads"] if g["polarity"]]
                    faults = [
                        (g, n)
                        for g, n in guards
                        if leaf(n).startswith(prefix)
                        and re.search(r"(?:^|_)(?:fault|error|err)$", leaf(n))
                        and self.val(n, t) == 1
                    ]
                    if len(faults) != 1 or ready not in {n for _, n in guards}:
                        continue
                    guard, fault = faults[0]
                    for b, _ in self.s.assignments[done]:
                        if not b["nonblocking"] or self.s.trigger(b, terminal, False) != (
                            terminal,
                            domain,
                            None,
                            True,
                        ):
                            continue
                        if self.s.assignment_active(b, terminal) is not True:
                            continue
                        if not any(
                            g["polarity"] and state in {n for n, _ in g["reads"]} for g in b["guards"]
                        ):
                            continue
                        if not re.search(
                            r"\b" + re.escape(leaf(done)) + r"\s*<=\s*(?:1'b)?1\s*;", self.source_text(b)
                        ):
                            continue
                        samples = [(n, t, True) for n in (valid, ready, write, fault, state)]
                        samples.extend(
                            [
                                (state, t, False),
                                (state, terminal, True),
                                (done, terminal, False),
                                (done, self.at, True),
                            ]
                        )
                        samples.extend((response, x, True) for x in tail)
                        for priority, source, n in (
                            (0, a["source"], state),
                            (1, b["source"], done),
                            (2, guard["source"], fault),
                        ):
                            self.emit(
                                "drain",
                                source,
                                priority,
                                n,
                                samples,
                                domain=domain,
                                trace_time_fs=t,
                                completion_fs=terminal,
                                unreturned_through_fs=self.at,
                            )

    def residency(self):
        """A hit upgrade may not silently commandeer a different resident way.

        This is an explanation of a timeout, not proof of an eviction or a
        guessed per-beat deadline. Require a pre-edge hit, captured replacement,
        matching accepted store and a persistent same-line fill blockage.
        """
        if len(self.clocks.domains) != 1:
            return
        domain = next(iter(self.clocks.domains))
        edges = self.edges(domain)
        if not edges or edges[-1] != self.at:
            return
        for sig in self.groups.values():
            lookups = interfaces(sig, ("addr", "hit", "way"))
            requests = interfaces(sig, ("addr", "valid", "ready", "write"))
            for prefix in interfaces(sig, ("way", "valid", "ready", "line_addr")):
                way, valid, ready, addr = [sig[prefix + x] for x in ("way", "valid", "ready", "line_addr")]
                if self.val(valid, self.at) != 1 or self.val(ready, self.at) != 0:
                    continue
                blocked = []
                for t in reversed(edges):
                    if [self.val(n, t) for n in (valid, ready)] != [1, 0]:
                        break
                    blocked.append(t)
                if len(blocked) < 2:
                    continue
                target = self.val(way, self.at)
                line = self.val(addr, self.at)
                if None in (target, line) or any(
                    self.val(way, t) != target or self.val(addr, t) != line for t in blocked
                ):
                    continue
                for a, _ in self.s.assignments[way]:
                    if a["sequential"] or a["guards"]:
                        continue
                    # Prove the mux branch. A matching value on an inactive
                    # input cannot establish a propagation path.
                    mux = re.search(
                        r"\b"
                        + re.escape(leaf(way))
                        + r"\s*=\s*(\w+)\s*\?\s*([\w\[\]]+)\s*:\s*([\w\[\]]+)\s*;",
                        self.source_text(a),
                    )
                    if not mux or mux[1] not in sig:
                        continue
                    sel = sig[mux[1]]
                    choice = self.val(sel, self.at)
                    if choice not in (0, 1) or any(self.val(sel, t) != choice for t in blocked):
                        continue
                    reg = sig.get(mux[2 if choice else 3])
                    if (
                        not reg
                        or reg not in {n for n, _ in a["reads"]}
                        or self.debug.aliases[reg] not in self.wave.signals
                    ):
                        continue
                    samples = self.wave.transitions(self.debug.aliases[reg], end_fs=self.at)
                    if not samples:
                        continue
                    capture = samples[-1][0]
                    if (
                        capture not in edges
                        or capture >= blocked[-1]
                        or self.val(reg, capture, False) != target
                    ):
                        continue
                    if self.val(reg, capture) in (None, target):
                        continue
                    accepts = [
                        (p, t)
                        for p in requests
                        for t in edges
                        if capture <= t < blocked[-1]
                        and [self.val(sig[p + k], t) for k in ("valid", "ready", "write", "addr")]
                        == [1, 1, 1, line]
                    ]
                    if len(accepts) != 1:
                        continue
                    request, accept = accepts[0]
                    for lookup in lookups:
                        hit, resident, address = [sig[lookup + k] for k in ("hit", "way", "addr")]
                        old = self.val(resident, capture)
                        if (
                            old in (None, target)
                            or self.val(reg, capture) != old
                            or any(
                                [self.val(n, t) for n in (hit, resident, address)] != [1, old, line]
                                for t in (capture, accept)
                            )
                        ):
                            continue
                        # A missing external array sample can leave one branch
                        # unknown. A known register change plus exclusion of
                        # every other writer proves the unique NBA producer.
                        possible = [
                            b
                            for b, _ in self.s.assignments[reg]
                            if self.s.assignment_active(b, capture) is not False
                        ]
                        if len(possible) != 1:
                            continue
                        for b in possible:
                            if not b["nonblocking"] or self.s.trigger(b, capture, False) != (
                                capture,
                                domain,
                                None,
                                True,
                            ):
                                continue
                            if len(b["reads"]) != 1 or self.s.assignment_active(b, capture) is False:
                                continue
                            src = b["reads"][0][0]
                            if src not in self.debug.aliases or self.val(src, capture) != target:
                                continue
                            if not re.search(
                                r"\b" + re.escape(leaf(reg)) + r"\s*<=\s*" + re.escape(leaf(src)) + r"\s*;",
                                self.source_text(b),
                            ):
                                continue
                            # Only the branch guarded by a known false eviction
                            # predicate computed directly from this hit.
                            blocking = [
                                n
                                for g in b["guards"]
                                if g["polarity"] is False
                                for n, _ in g["reads"]
                                if self.val(n, capture) == 0
                                and any(e["source"] == hit for e in self.s.incoming[n])
                            ]
                            if len(blocking) != 1:
                                continue
                            checks = [
                                (n, capture, True) for n in (hit, resident, address, reg, src, blocking[0])
                            ]
                            checks.append((reg, capture, False))
                            checks.extend(
                                (sig[request + k], accept, True)
                                for k in ("valid", "ready", "write", "addr")
                            )
                            checks.extend(
                                (n, t, True)
                                for n in (reg, sel, way, valid, ready, addr)
                                for t in (blocked[-1], self.at)
                            )
                            self.emit(
                                "residency",
                                b["source"],
                                0,
                                reg,
                                checks,
                                trace_time_fs=capture,
                                domain=domain,
                                accept_fs=accept,
                                stall_edges=len(blocked),
                                control_status="UNIQUE_CHANGED_REGISTER_DRIVER",
                            )
                            self.emit(
                                "residency",
                                a["source"],
                                1,
                                way,
                                checks,
                                trace_time_fs=blocked[-1],
                                domain=domain,
                                stall_edges=len(blocked),
                            )


def interfaces(sig, fields):
    return sorted(
        {
            k[: -len(fields[0])]
            for k in sig
            if k.endswith(fields[0]) and all(k[: -len(fields[0])] + f in sig for f in fields)
        }
    )


def promote(base, events):
    """Return a stable permutation. No numeric score threshold or path tie break."""
    order = checked_order(base)
    pool = set(order)
    support = {}
    for event in events:
        span = key(event)
        if span not in pool:
            raise ValueError("support outside frozen pool")
        if span not in support or event["priority"] < support[span]["priority"]:
            support[span] = event
    selected = []
    for level in sorted({e["priority"] for e in support.values()}):
        group = [k for k in order if k in support and support[k]["priority"] == level]
        if len(selected) + len(group) > 5:
            break
        selected.extend(group)

    def materialize(row, rank):
        k = key(row)
        if k not in selected:
            return {**row, "rank": rank}
        event = support[k]
        evidence = {f: event[f] for f in ("basis", "event_id", "evidence_id", "signal", "trace_time_fs")}
        if event.get("checker_id"):
            evidence["binding_evidence_id"] = event["checker_id"]
        features = {**row.get("ranking_features", {}), "traces": {event["family"]: evidence}}
        return {**row, "rank": rank, "ranking_features": features}

    by_key = dict(zip(order, base))
    ranked = selected + [k for k in order if k not in selected]
    return [materialize(by_key[k], i) for i, k in enumerate(ranked, 1)], selected


def obligation_suite(debug):
    start = monotonic()
    base = debug.ranking_suite["R11"]
    audit = {"events": [], "projection": "UNCHANGED", "status": "NO_WAVEFORM", "original_events": []}
    path = "design_spec.md"
    if debug.wave:
        audit["status"] = "NO_CHECK_TIME" if debug.time_fs is None else "NO_PUBLIC_SPEC"
    if debug.wave and debug.time_fs is not None and path in debug.challenge["inputs"]:
        spec = debug.store.public_path(path).read_text(errors="replace")
        bindings = spec_bindings(spec, debug.failure["message"], debug.checker_analysis)
        refs = {
            k: debug.store.add_span(
                path, 1 + spec.count("\n", 0, m.start()), 1 + spec.count("\n", 0, m.end())
            )
            for k, m in bindings.items()
        }
        groups = roles(debug)
        wave, status, n = project(debug, set(refs), groups)
        audit.update(
            projection=status,
            signal_requests=n,
            projected_signals=len(wave.signals),
            original_signals=len(debug.wave.signals),
            obligations=sorted(refs),
        )
        constants = enum_constants(debug) if "residency" in refs else {}

        def observe(index):
            o = Observation(debug, index, groups, refs, constants)
            for family in refs:
                getattr(o, family)()
            return o.events

        audit["original_events"] = observe(debug.wave)
        audit["events"] = observe(wave) if wave is not debug.wave else audit["original_events"]
        audit["status"] = (
            "SUPPORTED" if audit["events"] else "UNRESOLVED" if refs else "NO_MATCHED_CONTRACT"
        )
    result = {}
    for name in sorted(MODES):
        subset = (
            audit["original_events"]
            if name == "R12_original_projection"
            else [e for e in audit["events"] if name != "R12_without_" + e["family"]]
        )
        result[name], selected = promote(base, subset)
        if name == "R12":
            audit["selected"] = selected
    audit["seconds"] = monotonic() - start
    debug.obligation_audit = audit
    return result
