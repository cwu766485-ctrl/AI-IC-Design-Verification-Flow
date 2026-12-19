"""Persist and query a static dependency graph on the trusted side."""
import json
import re
from collections import defaultdict, deque
from pathlib import Path


def fixed_interval(selection):
    if selection is None:
        return None
    try:
        if selection["kind"] == "element":
            index = int(selection["index"])
            return index, index
        left, right = int(selection["left"]), int(selection["right"])
        if selection["kind"] == "IndexedUp":
            return left, left + right - 1
        if selection["kind"] == "IndexedDown":
            return left - right + 1, left
        return min(left, right), max(left, right)
    except (ValueError, TypeError, KeyError):
        return None


class DependencyGraph:
    def __init__(self):
        self.nodes = {}
        self.edges = []
        self.constructs = []
        self._keys = set()

    def edge(self, source, target, kind, **details):
        row = {"source": source, "target": target, "kind": kind, **details}
        key = json.dumps(row, sort_keys=True)
        if key not in self._keys:
            self._keys.add(key)
            self.edges.append(row)

    def ancestors(self, signal, max_depth=5):
        if max_depth < 0:
            raise ValueError("max_depth must be nonnegative")
        interval = None
        if signal not in self.nodes:
            match = re.fullmatch(r"(.+)\[(-?\d+)(?::(-?\d+))?\]", signal)
            if not match or match[1] not in self.nodes:
                raise KeyError(signal)
            signal = match[1]
            left, right = int(match[2]), int(match[3] or match[2])
            interval = min(left, right), max(left, right)
        incoming = defaultdict(list)
        for edge in self.edges:
            incoming[edge["target"]].append(edge)
        queue = deque([(signal, interval, 0)])
        visited = {(signal, interval)}
        result = []
        while queue:
            target, interval, depth = queue.popleft()
            if depth >= max_depth:
                continue
            for edge in incoming[target]:
                written = fixed_interval(edge.get("target_select"))
                if interval is not None and written is not None and (
                        written[1] < interval[0] or interval[1] < written[0]):
                    continue
                result.append(edge)
                source = edge["source"]
                selection = fixed_interval(edge.get("source_select"))
                key = source, selection
                if key not in visited:
                    visited.add(key)
                    queue.append((source, selection, depth+1))
        return result

    def write(self, path, manifest):
        with Path(path).open("x") as stream:
            json.dump({"schema_version": 1, "manifest": manifest,
                       "nodes": self.nodes, "edges": self.edges, "constructs": self.constructs}, stream)

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text())
        if data["schema_version"] != 1:
            raise ValueError("unsupported graph schema")
        graph = cls()
        graph.nodes = data["nodes"]
        graph.constructs = data["constructs"]
        for edge in data["edges"]:
            graph.edge(**edge)
        return graph
