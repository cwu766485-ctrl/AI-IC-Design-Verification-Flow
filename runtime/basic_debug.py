"""Generic compact log and citation controls for the C ablation arm."""
import json
from pathlib import Path

from runtime.evidence.evidence_packet import build_candidates
from runtime.evidence.evidence_store import EvidenceStore
from runtime.evidence.log_compactor import FAILURES
from runtime.hardware_debug import HardwareDebug


class PublicInputs:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.challenge = json.loads((self.root / "challenge.json").read_text())
        self.verify()

    verify = HardwareDebug.verify


class BasicDebug(HardwareDebug):
    """Identical evidence budget/citation machinery, no hardware analysis."""
    def __init__(self, root, config):
        self.root = Path(root).resolve()
        self.config = config
        self.challenge = json.loads((self.root / "challenge.json").read_text())
        self.verify()
        self.store = EvidenceStore.from_log(self.root, "failure.log",
                                            uvm_time_unit=config.get("uvm_time_unit"))
        self.failure = next(event for event in self.store.events if event["event_type"] in FAILURES)
        self.wave = None
        self.seeds = []
        self.ranking = []
        self.protocol_events = []
        self.candidates = build_candidates(self.store, [], [])
        self.wave_references = {}
        self.sent = set()
        self.delivered = set()
        self.total_estimate = 0
        self.max_total_estimate = None

    def query(self, query):
        if query["action"] == "expand" and query.get("method") not in {"get_failure_event", "get_rtl_span"}:
            raise ValueError("method unavailable in basic context arm")
        return super().query(query)
