"""Trusted hardware analysis and incremental evidence query session."""
import hashlib
import json
from pathlib import Path
import re
import time
from decimal import Decimal

from runtime.evidence.context_budget import item_id, LEVEL_BUDGETS, cost
from runtime.evidence.evidence_packet import build_candidates, rtl_candidates, candidate, packet
from runtime.evidence.evidence_store import EvidenceStore
from runtime.evidence.log_compactor import FAILURES
from runtime.evidence.excerpt_resolver import materialize_details
from runtime.diagnosis import validate_details
from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl
from runtime.localization.temporal_slice import TemporalSlicer
from runtime.localization.suspicious_rtl import rank, causal_rank
from runtime.localization.fault_seeds import select_seeds, waveform_projection, observed_fsm_transitions

class EvidenceBudgetExceeded(ValueError):
    pass


STATUSES = {"PATCH_SUBMITTED", "NO_VALID_PATCH", "INSUFFICIENT_EVIDENCE", "BUDGET_EXCEEDED", "TOOL_FAILURE"}


class HardwareDebug:
    def __init__(self, root, config, *, cache_dir=None):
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
        if cache_dir is not None:
            from runtime.hardware.graph_cache import load_or_build
            self.graph,report,cache_hit=load_or_build(self.root/"source",config["compile"],cache_dir)
        else:
            driver, compilation, report = compile_rtl(self.root / "source", manifest)
            if report["errors"]:
                raise ValueError("RTL elaboration failed")
            from runtime.hardware.signal_dependency import build
            self.graph = build(compilation, driver.sourceManager, self.root / "source")
            cache_hit=False
        self.compile_report = report
        self.analysis_breakdown = {"ast_graph_seconds": round(time.monotonic()-ast_start, 3),"ast_graph_cache_hit":cache_hit}
        first = next((event for event in self.store.events if event["event_type"] in FAILURES), None)
        if first is None:
            raise ValueError("no public failure event")
        self.failure = first
        self.time_fs = int(Decimal(str(first["time_ns"])) * 1000000) if first["time_ns"] is not None else None
        self.observed_failure_time_fs = self.time_fs
        waveform_start = time.monotonic()
        self.wave = self.clocks = None
        self.protocol_events = []
        waveform = config.get("waveform")
        self.aliases = config.get("aliases", {})
        legacy = config.get("signals") or self.infer_seeds()
        self.legacy_seeds = legacy[:8]
        self.log_seed_records = select_seeds(self.graph,self.failure,self.store.events,self.aliases,legacy,time_fs=self.time_fs)
        self.extra_projection_count = 0
        from runtime.waveform.observability import projection_requirements, inspect_contracts
        contract_signals, domains, protocols, anomalies = projection_requirements(config)
        if waveform is not None:
            if waveform["path"] not in challenge["inputs"]:
                raise ValueError("waveform is not sealed public evidence")
            from runtime.waveform import read_vcd
            from runtime.waveform.clock_mapper import ClockMapper
            required = waveform.get("signals")
            projection = None if required is None else list(dict.fromkeys([*required,*contract_signals,*waveform_projection(self.graph,self.aliases,self.log_seed_records)]))
            self.wave = read_vcd(self.store.public_path(waveform["path"]), signals=projection, allow_missing=True)
            self.extra_projection_count = sum(name in self.wave.signals for name in (projection or ()) if name not in (required or ()))
            self.clocks = ClockMapper(self.wave, domains, allow_missing=True)
        self.contract_reports, self.contract_violations, self.protocol_events = inspect_contracts(
            self.wave, self.clocks, protocols, anomalies, self.observed_failure_time_fs)
        for contract in config.get("anomaly_contracts", []):
            anchor = contract["evidence"]
            if anchor["path"] not in challenge["inputs"]:
                raise ValueError("anomaly contract requires sealed public evidence")
            self.store.add_span(anchor["path"], anchor["start_line"], anchor["end_line"])
        from runtime.localization.fault_seeds import resolve_signal
        for report in self.contract_reports:
            if report["status"] == "VIOLATION":
                events = [event for event in self.contract_violations
                          if event["contract_category"] == report["category"] and event["contract_index"] == report["index"]]
                report["mapped_signals"] = sorted({resolved for event in events for signal in event["signals"]
                                                   if (resolved := resolve_signal(self.graph,self.aliases,signal))})
                if not report["mapped_signals"]:
                    report["status"] = "UNMAPPED"
        self.analysis_breakdown["waveform_analysis_seconds"] = round(time.monotonic()-waveform_start, 3) if self.wave else 0
        slicing_start = time.monotonic()
        self.slicer = TemporalSlicer(self.graph, self.wave, self.clocks, self.aliases,
                                     dynamic_control=config.get("dynamic_control", True))
        if self.wave and self.time_fs is not None and not self.wave.start_fs <= self.time_fs <= self.wave.end_fs:
            self.time_fs = None
        self.fsm_events = observed_fsm_transitions(self.graph,self.wave,self.aliases,self.time_fs)
        reverse_aliases = {value: key for key, value in self.aliases.items()}
        protocol = [{**event, "signals": [reverse_aliases.get(s, s) for s in event["signals"]]}
                    for event in self.protocol_events]
        differences = []
        comparison = config.get("passing_waveform")
        if comparison and self.wave:
            if comparison["path"] not in challenge["inputs"]:
                raise ValueError("passing waveform is not sealed public input")
            from runtime.waveform.protocol_checker import compare_sampled
            from runtime.waveform.observability import wave_name, captured
            passing = read_vcd(self.store.public_path(comparison["path"]))
            passing_clocks = ClockMapper(passing, domains, allow_missing=True)
            names = [wave_name(name,self.aliases) for name in comparison["signals"]]
            domain = comparison["domain"]
            if any(not captured(wave,name) for wave in (self.wave,passing) for name in names):
                self.contract_reports.append({"category":"reference","status":"MISSING_SIGNAL"})
            elif any(not clocks.edges.get(domain) or clocks.uncertain.get(domain) for clocks in (self.clocks,passing_clocks)):
                self.contract_reports.append({"category":"reference","status":"UNKNOWN_CLOCK"})
            else:
                for row in compare_sampled(self.wave, passing, self.clocks, passing_clocks, domain, names):
                    time_fs = self.clocks.edges[domain][row["cycle"]-1]
                    if self.observed_failure_time_fs is None or time_fs <= self.observed_failure_time_fs:
                        differences.append({**row,"signal":reverse_aliases.get(row["signal"],row["signal"]),"time_fs":time_fs})
                self.contract_reports.append({"category":"reference","status":"VIOLATION" if differences else "NO_CONFIRMED_DIVERGENCE"})
        self.differences = differences
        self.seed_records = select_seeds(self.graph, self.failure, self.store.events, self.aliases, legacy,
            wave=self.wave,time_fs=self.time_fs,protocol_events=protocol,divergences=differences,fsm_events=self.fsm_events)
        seed_limit=config.get("seed_limit",24)
        if type(seed_limit) is not int or not 1<=seed_limit<=24:
            raise ValueError("seed limit must be between 1 and 24")
        self.seed_records=self.seed_records[:seed_limit]
        if not self.seed_records:
            raise ValueError("no fault seed could be resolved")
        self.seeds = [row["signal"] for row in self.seed_records]
        self.slice_limits = {"max_depth": 20, "max_nodes": 1200, "max_edges": 6000}
        self.slices = [self.slicer.slice(row["signal"],row["time_fs"],**self.slice_limits) for row in self.seed_records]
        static_slicer = TemporalSlicer(self.graph)
        self.static_slices = [static_slicer.slice(row["signal"],**self.slice_limits) for row in self.seed_records] if self.wave else self.slices
        from runtime.localization.obligation_trace import MODES as obligation_modes
        self.ranking_mode = config.get("ranking_mode","R5")
        if self.ranking_mode == "R0":
            from runtime.phase9_offline import keyword_ranking
            self.ranking = [{**row,"rank":i,"signals":[],"reasons":["public log keyword overlap"]}
                            for i,row in enumerate(keyword_ranking(self.root,config,self.failure),1)]
            largest = max((row["score"] for row in self.ranking),default=1)
            for row in self.ranking: row["score"] /= largest
        elif self.ranking_mode == "R1":
            self.ranking = rank(self.static_slices,weights={"D":1,"T":0,"A":0,"F":0,"P":0})
        elif self.ranking_mode == "R2":
            legacy_slices = [self.slicer.slice(signal,self.time_fs,**self.slice_limits) for signal in self.legacy_seeds]
            self.ranking = rank(legacy_slices,failure_signals=self.legacy_seeds,protocol_events=protocol,
                                differences=[row["signal"] for row in differences])
        elif self.ranking_mode in obligation_modes or self.ranking_mode in {"R6","R7","R8","R9","R10","R11","R11_local","R11_contrast","single_temporal","R10_fixed_no_transaction","R10_fixed_no_checker"}:
            from runtime.localization.advanced_ranking import ranking_suite
            self.ranking_suite,self.anomalies,self.ranking_groups=ranking_suite(self)
            if self.ranking_mode.startswith(("R10","R11")) or self.ranking_mode in obligation_modes:
                from runtime.localization.evidence_guided import evidence_rankings
                fixed = evidence_rankings(self,transaction_enabled=self.ranking_mode!="R10_fixed_no_transaction",
                                          checker_enabled=self.ranking_mode!="R10_fixed_no_checker")
                self.ranking_suite.update(fixed)
                if self.ranking_mode.startswith("R10_fixed_"):
                    self.ranking_suite[self.ranking_mode]=fixed["R10"]
                if self.ranking_mode.startswith("R11") or self.ranking_mode in obligation_modes:
                    from runtime.localization.transaction_contrast import contrast_suite
                    self.ranking_suite.update(contrast_suite(self,self.checker_analysis))
                if self.ranking_mode in obligation_modes:
                    from runtime.localization.obligation_trace import obligation_suite
                    self.ranking_suite.update(obligation_suite(self))
            self.ranking=self.ranking_suite[self.ranking_mode]
        else:
            self.ranking = causal_rank(self.slices,self.seed_records,mode=self.ranking_mode,
                                       wave_available=self.wave is not None,recovery=self.static_slices)
        self.analysis_breakdown["slicing_ranking_seconds"] = round(time.monotonic()-slicing_start, 3)
        evidence_events = [event for event in self.protocol_events
                           if self.observed_failure_time_fs is None or event["time_fs"] <= self.observed_failure_time_fs]
        self.candidates = build_candidates(self.store, self.ranking[:200], evidence_events)
        if self.ranking_mode.startswith("R10"):
            self.candidates.extend(self.trace_candidates)
        self.init_delivery_state()

    def init_delivery_state(self):
        self.wave_references = {}
        self.sent = set()
        self.delivered = set()
        self.exact_delivered = set()
        self.exact_ranges = []
        self.total_estimate = 0
        self.max_total_estimate = None
        self._reply_limit = None
        self.last_validation = None
        self.query_count = 0
        self.provider_usage = {key:"UNKNOWN" for key in ("input_tokens","cached_input_tokens","output_tokens")}
        self.provider_token_budget = None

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
                for event in reversed([row for row in self.store.events if row["start_line"] < self.failure["start_line"]]):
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
        if self._reply_limit is not None:
            limit = min(limit,self._reply_limit)
        if self.max_total_estimate is not None:
            limit = min(limit, self.max_total_estimate - self.total_estimate)
        if limit <= 0:
            raise EvidenceBudgetExceeded("evidence budget exhausted")
        def reference(item):
            content=item["content"]
            return content.get("citation",content) if isinstance(content,dict) else {}

        def covered(item):
            if item["kind"] not in {"RTL","SPEC"} or item["mandatory"]:
                return False
            ref=reference(item)
            return any(ref.get("path")==path and start<=ref.get("start_line",0)<=ref.get("end_line",0)<=end
                       for path,start,end in self.exact_ranges)

        candidates=[item for item in candidates if not covered(item)]
        try:
            result = packet(candidates, level, already=self.sent | self.exact_delivered, budget=limit,ranked_head=True,
                            evidence_mode=self.config.get("evidence_mode","E0"),ranking=self.ranking,
                            groups=getattr(self,"ranking_groups",{}),prior_ranges=self.exact_ranges)
        except ValueError as exc:
            if "budget" in str(exc):
                raise EvidenceBudgetExceeded(str(exc)) from exc
            raise
        if self.wave:
            self.bind_wave_ids(self.config["waveform"]["path"], result["items"], wave=wave)
        identifiers = {item["id"] for item in result["items"]}
        self.sent.update(item_id(item["kind"], item["content"]) for item in result["items"])
        self.delivered.update(identifiers)
        for item in result["items"]:
            ref=reference(item)
            if all(key in ref for key in ("path","start_line","end_line","excerpt")) and not ref.get("display_truncated"):
                self.exact_delivered.add(item["id"])
                self.exact_ranges.append((ref["path"],ref["start_line"],ref["end_line"]))
        self.total_estimate += result["estimated_tokens"]
        return result

    def query(self, query):
        # Commit delivery state only when the full serialized reply fits. A
        # failed batch must not mark evidence as delivered to the model.
        before = self.total_estimate
        snapshot = (self.sent.copy(), self.delivered.copy(), self.exact_delivered.copy(),
                    self.exact_ranges[:], self.wave_references.copy())
        try:
            result = self._query(query)
            actual = cost(result)
            if self.max_total_estimate is not None and before+actual>self.max_total_estimate:
                raise EvidenceBudgetExceeded("session evidence budget exhausted")
        except Exception:
            self.sent,self.delivered,self.exact_delivered,self.exact_ranges,self.wave_references=snapshot
            self.total_estimate=before
            raise
        finally:
            self._reply_limit=None
        self.total_estimate=before+actual
        self.query_count+=1
        return result

    def batch(self, queries, budget):
        if type(budget) is not int or not 1024<=budget<=LEVEL_BUDGETS["L2"] or not 1<=len(queries)<=8:
            raise ValueError("invalid batch budget or query count")
        if any(not isinstance(q,dict) or q.get("action") not in {"analyze","evidence","expand"} for q in queries):
            raise ValueError("batch accepts evidence retrieval only")
        if self.max_total_estimate is not None:
            budget=min(budget,self.max_total_estimate-self.total_estimate)
        replies=[]
        for index,query in enumerate(queries):
            remaining=budget-cost({"replies":replies})-256*(len(queries)-index)
            if remaining<=0:
                raise EvidenceBudgetExceeded("batch evidence budget exhausted")
            # Keep capacity for later queries, but allow the standard L0/L1
            # caps to consume less and return their unused space to the batch.
            self._reply_limit=remaining//(len(queries)-index)
            replies.append(self._query(query))
        result={"replies":replies,"budget":budget}
        if cost(result)>budget:
            raise EvidenceBudgetExceeded("batch envelope exceeds budget")
        return result

    def _query(self, query):
        action = query["action"]
        if action == "investigate":
            return self.batch([{"action":"analyze"},{"action":"evidence","level":"L1"}],query.get("budget",12000))
        if action == "batch":
            return self.batch(query["queries"],query.get("budget",12000))
        if action == "state":
            return {"failure_event_id":self.failure["event_id"],"delivered_count":len(self.delivered),
                    "resolved_reference_count":len(self.exact_delivered),"query_count":self.query_count,
                    "local_context_bytes":self.total_estimate,"local_budget":self.max_total_estimate,
                    "last_public_validation":self.last_validation,"ranked_spans":len(self.ranking),
                    "provider_usage":self.provider_usage,"provider_token_budget":self.provider_token_budget,
                    "budget_enforcement":"post_turn",
                    "known_evidence_ids":sorted(self.exact_delivered)[:12]}
        if action == "estimate":
            level=query.get("level","L1")
            limit=LEVEL_BUDGETS[level]
            remaining=None if self.max_total_estimate is None else max(0,self.max_total_estimate-self.total_estimate)
            return {"local_reply_upper_bound":min(limit,remaining) if remaining is not None else limit,
                    "local_remaining":remaining,"provider_request_tokens":"UNKNOWN"}
        if action == "analyze":
            first_violation = next((event for event in self.protocol_events if "VIOLATION" in event["type"]
                                    and (getattr(self,"observed_failure_time_fs",None) is None
                                         or event["time_fs"] <= self.observed_failure_time_fs)), None)
            return {"failure_event_id": self.failure["event_id"], "observed_failure_time_ns": self.failure["time_ns"],
                    "first_observed_protocol_violation": first_violation,
                    "internal_fault_cycle": None, "waveform_available": self.wave is not None,
                    "seeds": self.seeds[:8], "seed_count":len(self.seeds), "ranking_mode":getattr(self,"ranking_mode","basic"),
                    "ranked_spans": len(self.ranking), "evidence_mode":self.config.get("evidence_mode","E0"),
                    "packet": self.deliver(self.candidates, "L0")}
        if action == "evidence":
            return self.deliver(self.candidates, query.get("level", "L1"))
        if action != "expand":
            raise ValueError("unsupported evidence action")
        method = query["method"]
        args = query.get("args", {})
        candidates = []
        if method in {"get_failure_event", "get_rtl_span", "get_trace_source"}:
            if method == "get_failure_event":
                identifier = args["event_id"]
                if not identifier.startswith("EVT_"):
                    raise ValueError("expected an event ID")
            elif method == "get_trace_source":
                identifier = args["evidence_id"]
                if not identifier.startswith("SRC_") or identifier not in self.store.references:
                    raise ValueError("expected an indexed source evidence ID")
                if self.store.references[identifier]["path"] not in self.challenge["inputs"]:
                    raise ValueError("source evidence is not sealed")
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
            candidates = rtl_candidates(self.store,ranking[:30])
            for edge in sliced["edges"][:40]:
                candidates.append(candidate("DEPENDENCY", edge, .7,
                                            features=[edge["source"][0], edge["target"][0]]))
        elif method == "get_ranked_suspects":
            offset,limit=args.get("offset",0),args.get("limit",30)
            if type(offset) is not int or type(limit) is not int or offset<0 or not 1<=limit<=100:
                raise ValueError("invalid ranking page")
            candidates=rtl_candidates(self.store,self.ranking[offset:offset+limit])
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
