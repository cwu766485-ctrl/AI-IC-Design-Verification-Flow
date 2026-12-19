"""Trusted hardware analysis and incremental evidence query session."""
import hashlib
import json
from pathlib import Path
import re
import time
from decimal import Decimal

from runtime.evidence.context_budget import item_id, LEVEL_BUDGETS
from runtime.evidence.evidence_packet import build_candidates, candidate, packet
from runtime.evidence.evidence_store import EvidenceStore
from runtime.evidence.log_compactor import FAILURES
from runtime.evidence.excerpt_resolver import materialize_details
from runtime.diagnosis import validate_details
from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl
from runtime.localization.temporal_slice import TemporalSlicer
from runtime.localization.suspicious_rtl import rank

class EvidenceBudgetExceeded(ValueError):
    pass


STATUSES = {"PATCH_SUBMITTED", "NO_VALID_PATCH", "INSUFFICIENT_EVIDENCE", "BUDGET_EXCEEDED", "TOOL_FAILURE"}


class HardwareDebug:
    def __init__(self, root, config):
        self.root = Path(root).resolve()
        self.config = config
        challenge = json.loads((self.root / "challenge.json").read_text())
        self.challenge = challenge
        self.verify()
        self.store = EvidenceStore.from_log(self.root, "failure.log", uvm_time_unit=config.get("uvm_time_unit"))
        ast_start = time.monotonic()
        manifest = CompileManifest.from_vcs(self.root / "source", **config["compile"])
        if manifest.files and challenge["commands"][0] != config["compile"]["argv"]:
            raise ValueError("compile command differs from public challenge")
        driver, compilation, report = compile_rtl(self.root / "source", manifest)
        if report["errors"]:
            raise ValueError("RTL elaboration failed")
        from runtime.hardware.signal_dependency import build
        self.graph = build(compilation, driver.sourceManager, self.root / "source")
        self.compile_report = report
        self.analysis_breakdown = {"ast_graph_seconds": round(time.monotonic()-ast_start, 3)}
        waveform_start = time.monotonic()
        self.wave = self.clocks = None
        self.protocol_events = []
        waveform = config.get("waveform")
        self.aliases = config.get("aliases", {})
        if waveform is not None:
            if waveform["path"] not in challenge["inputs"]:
                raise ValueError("waveform is not sealed public evidence")
            from runtime.waveform import read_vcd
            from runtime.waveform.clock_mapper import ClockMapper
            from runtime.waveform.protocol_checker import analyze
            self.wave = read_vcd(self.store.public_path(waveform["path"]), signals=waveform.get("signals"))
            self.clocks = ClockMapper(self.wave, waveform.get("domains", {}))
            self.protocol_events = analyze(self.wave, self.clocks, waveform.get("contracts", []))
        self.analysis_breakdown["waveform_analysis_seconds"] = round(time.monotonic()-waveform_start, 3) if self.wave else 0
        slicing_start = time.monotonic()
        self.slicer = TemporalSlicer(self.graph, self.wave, self.clocks, self.aliases)
        first = next((event for event in self.store.events if event["event_type"] in FAILURES), None)
        if first is None:
            raise ValueError("no public failure event")
        self.failure = first
        self.time_fs = int(Decimal(str(first["time_ns"])) * 1000000) if first["time_ns"] is not None else None
        if self.wave and self.time_fs is not None and not self.wave.start_fs <= self.time_fs <= self.wave.end_fs:
            self.time_fs = None
        seeds = config.get("signals") or self.infer_seeds()
        self.seeds = seeds[:8]
        self.slice_limits = {"max_depth": 12, "max_nodes": 600, "max_edges": 3000}
        slices = [self.slicer.slice(signal, self.time_fs, **self.slice_limits)
                  for signal in self.seeds]
        self.slices = slices
        reverse_aliases = {value: key for key, value in self.aliases.items()}
        protocol = [{**event, "signals": [reverse_aliases.get(s, s) for s in event["signals"]]}
                    for event in self.protocol_events]
        differences = []
        comparison = config.get("passing_waveform")
        if comparison and self.wave:
            if comparison["path"] not in challenge["inputs"]:
                raise ValueError("passing waveform is not sealed public input")
            from runtime.waveform.protocol_checker import compare_sampled
            passing = read_vcd(self.store.public_path(comparison["path"]))
            passing_clocks = ClockMapper(passing, waveform["domains"])
            differences = [reverse_aliases.get(row["signal"], row["signal"]) for row in compare_sampled(
                self.wave, passing, self.clocks, passing_clocks, comparison["domain"], comparison["signals"])]
        self.ranking = rank(slices, failure_signals=self.seeds, protocol_events=protocol, differences=differences)
        self.analysis_breakdown["slicing_ranking_seconds"] = round(time.monotonic()-slicing_start, 3)
        self.candidates = build_candidates(self.store, self.ranking[:100], self.protocol_events)
        self.wave_references = {}
        self.sent = set()
        self.delivered = set()
        self.total_estimate = 0
        self.max_total_estimate = None

    def verify(self):
        for name, digest in self.challenge["inputs"].items():
            path = (self.root / name).resolve()
            if not path.is_relative_to(self.root) or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError("public input seal mismatch")

    def infer_seeds(self):
        text = (self.failure["message"] + " " + (self.failure["tag"] or "")).lower()
        tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))
        top = self.config["compile"]["top"]
        outputs = [name for name, row in self.graph.nodes.items()
                   if name.startswith(top + ".") and name.count(".") == 1 and row.get("direction") == "Out"]
        signals = [name for name, row in self.graph.nodes.items() if row.get("kind") in {"SIGNAL", "PORT"} and
                   name.rsplit(".", 1)[-1].lower() in tokens]
        explicit = set(self.failure.get("related_signals", []))
        if re.search(r"timeout|timed out|did not finish|early.done|completion", text):
            priorities = ("done", "busy", "valid", "ready", "error")
        elif re.search(r"mismatch|expected|observed|data", text):
            priorities = ("data", "result", "valid", "error", "ready")
        else:
            priorities = ("ready", "valid", "error", "done", "data")
        def key(name):
            leaf = name.rsplit(".", 1)[-1].lower()
            return (0 if name in explicit or leaf in explicit else 1,
                    0 if name in outputs else 1,
                    min((i for i, term in enumerate(priorities) if term in leaf), default=len(priorities)),
                    0 if leaf in tokens else 1, name.count("."), name)
        ordered = sorted(set(signals) | set(outputs), key=key)
        # Public event records can identify an engine index. Resolve that bit
        # through the elaborated completion vector to the actual RTL producer.
        # For a timeout, the most recent matching launch supplies the index.
        engine = re.search(r"\beng=(\d+)\b", text)
        if not engine:
            opcode = re.search(r"\bop[= ]+(0x[0-9a-f]+)", text)
            if opcode:
                for event in reversed(self.store.events[:self.failure["start_line"]]):
                    message = event["message"].lower()
                    if opcode[1] in message and ("launch" in (event["tag"] or "").lower()):
                        engine = re.search(r"\beng=(\d+)\b", message)
                        if engine:
                            break
        vector = top + ".engine_done"
        if engine and vector in outputs and int(engine[1]) < self.graph.nodes[vector]["width"]:
            from runtime.hardware.graph_store import fixed_interval
            index = int(engine[1])
            sources = [edge["source"] for edge in self.graph.edges if edge["target"] == vector
                       and edge.get("target_select") is not None and
                       fixed_interval(edge["target_select"]) is not None and
                       fixed_interval(edge["target_select"])[0] <= index <= fixed_interval(edge["target_select"])[1]]
            prefixes = {name.rsplit(".", 1)[-1].removesuffix("_done") + "_" for name in sources
                        if name.endswith("_done")}
            if prefixes:
                focused = [name for name in ordered if any(name.rsplit(".", 1)[-1].startswith(prefix)
                                                           for prefix in prefixes)]
                bit = f"{vector}[{index}]"
                if re.search(r"timeout|timed out|did not finish|early.done|completion", text):
                    return [bit, *focused, *[name for name in ordered if name not in focused]]
                return focused + [bit, *[name for name in ordered if name not in focused]]
        return ordered

    def bind_wave_ids(self, path, candidates=None, wave=None):
        wave = self.wave if wave is None else wave
        for item in self.candidates if candidates is None else candidates:
            if item["kind"] not in {"WAVE", "WAVE_SAMPLE"}:
                continue
            event = item["content"]
            names = event.get("signals") or [event["signal"]]
            refs = []
            # Protocol events sample before the active edge; transition
            # events and settled waveform windows use the settled value.
            before = event.get("phase") == "before" or (
                "domain" in event and "before" not in event)
            for index, name in enumerate(names):
                if name is None:
                    continue
                sample_time = event.get("origin_time_fs", event["time_fs"]) if index == 0 else event["time_fs"]
                sample_times = [sample_time]
                if "previous_time_fs" in event:
                    sample_times.append(event["previous_time_fs"])
                for time in sample_times:
                    try:
                        span = wave.citation(name, time, before=before)
                    except KeyError:
                        continue
                    if span:
                        refs.append(self.store.register_reference({"path": path, "sha256": wave.sha256,
                                                                  "start_line": span[0], "end_line": span[1]}))
            if refs:
                self.wave_references[item["id"]] = sorted(set(refs))

    def deliver(self, candidates, level, budget=None, *, wave=None):
        limit = LEVEL_BUDGETS[level] if budget is None else budget
        if self.max_total_estimate is not None:
            limit = min(limit, self.max_total_estimate - self.total_estimate)
        if limit <= 0:
            raise EvidenceBudgetExceeded("evidence budget exhausted")
        try:
            result = packet(candidates, level, already=self.sent, budget=limit)
        except ValueError as exc:
            if "budget" in str(exc):
                raise EvidenceBudgetExceeded(str(exc)) from exc
            raise
        if self.wave:
            self.bind_wave_ids(self.config["waveform"]["path"], result["items"], wave=wave)
        identifiers = {item["id"] for item in result["items"]}
        self.sent.update(item_id(item["kind"], item["content"]) for item in result["items"])
        self.delivered.update(identifiers)
        self.total_estimate += result["estimated_tokens"]
        return result

    def query(self, query):
        action = query["action"]
        if action == "analyze":
            first_violation = next((event for event in self.protocol_events if "VIOLATION" in event["type"]), None)
            return {"failure_event_id": self.failure["event_id"], "observed_failure_time_ns": self.failure["time_ns"],
                    "first_observed_protocol_violation": first_violation,
                    "internal_fault_cycle": None, "waveform_available": self.wave is not None,
                    "seeds": self.seeds, "ranked_spans": len(self.ranking),
                    "packet": self.deliver(self.candidates, "L0")}
        if action == "evidence":
            return self.deliver(self.candidates, query.get("level", "L1"))
        if action != "expand":
            raise ValueError("unsupported evidence action")
        method = query["method"]
        args = query.get("args", {})
        candidates = []
        if method in {"get_failure_event", "get_rtl_span"}:
            if method == "get_failure_event":
                identifier = args["event_id"]
                if not identifier.startswith("EVT_"):
                    raise ValueError("expected an event ID")
            else:
                path = args["path"]
                start, end = args["start_line"], args["end_line"]
                if not path.startswith("source/") or path not in self.challenge["inputs"] or not 1 <= start <= end <= start+80:
                    raise ValueError("invalid source span")
                identifier = self.store.add_span(path, start, end)
            candidates = [candidate("CITATION", self.store.resolve(identifier), 1, identifier=identifier, mandatory=True)]
        elif method in {"expand_signal_dependency", "get_driver_cone", "get_dependency_path"}:
            signal = args["signal"]
            sliced = self.slicer.slice(signal, args.get("time_fs", self.time_fs),
                                      max_depth=min(12, args.get("depth", 4)), max_nodes=200, max_edges=800)
            ranking = rank([sliced])
            candidates = [item for item in build_candidates(self.store, ranking[:30], []) if item["kind"] == "RTL"]
            for edge in sliced["edges"][:40]:
                candidates.append(candidate("DEPENDENCY", edge, .7,
                                            features=[edge["source"][0], edge["target"][0]]))
        elif method == "get_ranked_suspects":
            candidates = [item for item in self.candidates if item["kind"] == "RTL"]
        elif method in {"get_waveform_window", "get_register_history"}:
            if not self.wave:
                return {"status": "NO_WAVEFORM", "fallback": "log and static dependency graph"}
            return self.waveform_query(args)
        elif method == "get_protocol_context":
            candidates = [candidate("WAVE", event, 1) for event in self.protocol_events
                          if args["start_fs"] <= event["time_fs"] <= args["end_fs"]][:100]
        else:
            raise ValueError("unknown evidence query")
        return self.deliver(candidates, "L2")

    def waveform_query(self, args):
        from runtime.waveform import read_vcd

        names = list(dict.fromkeys(self.aliases.get(name, name) for name in args["signals"][:16]))
        start, end = args["start_fs"], args["end_fs"]
        if not self.wave.start_fs <= start <= end <= self.wave.end_fs:
            raise ValueError("waveform window outside capture")

        def available(index):
            present = []
            for name in names:
                try:
                    index._access(name)
                except KeyError:
                    continue
                present.append(name)
            return present

        wave = self.wave
        if len(available(wave)) != len(names):
            # Lazily scan the sealed public VCD for signals outside the initial projection.
            path = self.store.public_path(self.config["waveform"]["path"])
            wave = read_vcd(path, signals=names, start_fs=start, end_fs=end, allow_missing=True)
            if wave.sha256 != self.wave.sha256:
                raise ValueError("waveform seal changed")
        present = available(wave)
        window = wave.window(present, start, end, max_changes=100)
        candidates = [candidate("WAVE_SAMPLE", row, 1) for row in window["changes"]]
        unavailable = [name for name in names if name not in present]
        if unavailable or window["truncated"]:
            candidates.append(candidate("WAVE_QUERY_STATUS", {"unavailable_signals": unavailable,
                                        "window_truncated": window["truncated"]}, 1, mandatory=True))
        return self.deliver(candidates, "L2", wave=wave)

    def materialize(self, diagnosis):
        if diagnosis.get("challenge_id") != self.challenge["challenge_id"]:
            raise ValueError("diagnosis challenge mismatch")
        details = dict(diagnosis["diagnosis_details"])
        identifiers = details.pop("evidence_ids", None)
        if identifiers is None or not identifiers or not all(i in self.delivered and
              (i in self.store.references or i in self.wave_references) for i in identifiers):
            raise ValueError("diagnosis must cite delivered, resolvable evidence IDs")
        resolved = [ref for identifier in identifiers for ref in self.wave_references.get(identifier, [identifier])]
        details["supporting_evidence"] = [{"evidence_id": identifier} for identifier in dict.fromkeys(resolved)]
        details = materialize_details(details, self.store)
        validate_details(details, self.root)
        return {**diagnosis, "diagnosis_details": details}
