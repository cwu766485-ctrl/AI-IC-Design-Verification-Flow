"""Index frozen public logs and source spans, with hash-checked retrieval."""
import hashlib
import json
from pathlib import Path

from runtime.evidence.event_extractor import extract
from runtime.evidence.excerpt_resolver import resolve
from runtime.evidence.log_parser import parse


class EvidenceStore:
    def __init__(self, root, events=None, references=None):
        self.root = Path(root).resolve()
        self.events = events or []
        self.references = references or {}

    @classmethod
    def from_log(cls, root, path, *, uvm_time_unit=None, clock_edges=None):
        store = cls(root)
        data = store.public_path(path).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        store.events = list(extract(parse(data.decode(errors="replace").splitlines(), uvm_time_unit), clock_edges))
        for event in store.events:
            store.references[event["event_id"]] = {"path": str(path), "sha256": digest,
                                                   "start_line": event["start_line"], "end_line": event["end_line"]}
        return store

    def public_path(self, name):
        path = self.root / name
        if Path(name).is_absolute() or not path.resolve().is_relative_to(self.root) or not path.is_file():
            raise ValueError("invalid public evidence path")
        return path

    def add_span(self, path, start, end):
        digest = hashlib.sha256(self.public_path(path).read_bytes()).hexdigest()
        reference = {"path": str(path), "sha256": digest, "start_line": start, "end_line": end}
        resolve(self.root, reference)
        return self.register_reference(reference)

    def register_reference(self, reference):
        """Register an exact span previously indexed from verified public data."""
        self.public_path(reference["path"])
        if not 1 <= reference["start_line"] <= reference["end_line"]:
            raise ValueError("invalid evidence span")
        identifier = "SRC_" + hashlib.sha256(json.dumps(reference, sort_keys=True).encode()).hexdigest()
        self.references[identifier] = reference
        return identifier

    def resolve(self, identifier):
        return resolve(self.root, self.references[identifier])

    def write(self, path):
        with Path(path).open("x") as stream:
            json.dump({"schema_version": 1, "events": self.events, "references": self.references}, stream)

    @classmethod
    def load(cls, root, path):
        data = json.loads(Path(path).read_text())
        if data["schema_version"] != 1:
            raise ValueError("unsupported evidence schema")
        return cls(root, data["events"], data["references"])
