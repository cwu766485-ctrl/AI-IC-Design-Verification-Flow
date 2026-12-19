"""Faster cold and warm loads for the frozen public RTL graph.

The v1 cache key, digest, insertion order and on-disk JSON stay interoperable
with runtime.hardware.graph_cache. Only a private trusted cache may be used.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

from runtime.hardware.graph_cache import cache_key
from runtime.hardware.graph_store import DependencyGraph
from runtime.hardware.rtl_ast import compile_rtl


def _build(compilation, manager, root):
    from runtime.hardware.signal_dependency import Builder

    class CachedBuilder(Builder):
        def __init__(self):
            super().__init__(manager, root)
            self.paths = {}
            self.spans = {}

        def span(self, node):
            # Repeated guards, generated instances and edges frequently share
            # the exact source locations. Keep macro expansion locations in
            # the key and resolve the original buffer before looking up paths.
            region = getattr(node, "sourceRange", None)
            location = region.start if region else getattr(node, "location", None)
            if location is None:
                return None
            key = (location, region.end if region else location)
            if key not in self.spans:
                original = manager.getFullyOriginalLoc(location)
                buffer = original.buffer
                if buffer not in self.paths:
                    path = Path(str(manager.getFullPath(buffer))).resolve()
                    self.paths[buffer] = (path.relative_to(self.root).as_posix()
                                          if path.is_relative_to(self.root) else None)
                path = self.paths[buffer]
                if path is None:
                    return None
                start = manager.getLineNumber(original)
                end = manager.getLineNumber(manager.getFullyOriginalLoc(region.end)) if region else start
                self.spans[key] = dict(path=path, start_line=start, end_line=max(start, end))
            return self.spans[key].copy()

    return CachedBuilder().build(compilation.getRoot())


class _LoadedGraph(DependencyGraph):
    """The builder already deduplicated edges. Index them only on mutation."""

    def __init__(self, info):
        self.nodes = info["nodes"]
        self.constructs = info["constructs"]
        self.edges = info["edges"]

    @property
    def _keys(self):
        if not hasattr(self, "_edge_keys"):
            self._edge_keys = {json.dumps(row, sort_keys=True) for row in self.edges}
        return self._edge_keys


def _digest(info):
    encoded = json.dumps(info, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def load_or_build(root, config, cache_dir):
    key, manifest = cache_key(root, config)
    cache = Path(cache_dir)
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    meta = cache.lstat()
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o022:
        raise ValueError("untrusted graph cache directory")
    path = cache / f"{key}.json"
    if path.is_symlink():
        raise ValueError("unexpected cache symlink")
    if path.exists():
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            meta = os.fstat(fd)
            if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o022:
                raise ValueError("untrusted graph cache entry")
            data = json.load(stream)
        info = data["graph"]
        if (data["key"] != key or info["schema_version"] != 1
                or _digest(info) != data["graph_sha256"]):
            raise ValueError("graph cache integrity mismatch")
        return _LoadedGraph(info), info["manifest"], True

    driver, compilation, report = compile_rtl(root, manifest)
    if report["errors"]:
        raise ValueError("RTL elaboration failed")
    graph = _build(compilation, driver.sourceManager, root)
    if cache_key(root, config)[0] != key:
        raise ValueError("source snapshot changed during analysis")
    info = {"schema_version": 1, "manifest": report, "nodes": graph.nodes,
            "edges": graph.edges, "constructs": graph.constructs}
    data = {"key": key, "graph_sha256": _digest(info), "graph": info}
    # dumps uses the accelerated one-shot encoder. Preserve the original
    # compact layout and atomic publication, including for concurrent readers.
    fd, tmp = tempfile.mkstemp(prefix=".graph-", dir=cache)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(json.dumps(data, separators=(",", ":")))
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return graph, report, False
