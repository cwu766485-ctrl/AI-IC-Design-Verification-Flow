"""Content-addressed elaboration-derived index and dependency graph cache."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.graph_store import DependencyGraph
from runtime.hardware.rtl_ast import compile_rtl


def cache_key(root, config):
    import pyslang

    root = Path(root).resolve()
    manifest = CompileManifest.from_vcs(root, **config)
    # Source-local includes can be absent from the original filelist.
    # Hash the complete frozen source snapshot, including arbitrary include suffixes.
    inputs = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError("nonregular input in analysis snapshot")
        if path.is_file():
            with path.open("rb") as stream:
                inputs[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    implementation = {}
    for name in ("rtl_ast.py", "compile_manifest.py", "graph_store.py", "signal_dependency.py",
                 "hierarchy.py", "symbol_index.py", "graph_cache.py"):
        implementation[name] = hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
    payload = {"schema_version": 1, "pyslang_version": pyslang.__version__,
               "config": config, "manifest": manifest.to_dict(), "inputs": inputs,
               "implementation": implementation}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest(), manifest


def load_or_build(root, config, cache_dir):
    """Cache normalized AST constructs/diagnostics and graph, not live slang handles."""
    from runtime.hardware.signal_dependency import build

    key, manifest = cache_key(root, config)
    cache = Path(cache_dir)
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = cache / f"{key}.json"
    if path.exists():
        if path.is_symlink():
            raise ValueError("unexpected cache symlink")
        data = json.loads(path.read_text())
        encoded = json.dumps(data["graph"], sort_keys=True, separators=(",", ":"))
        if data["key"] != key or hashlib.sha256(encoded.encode()).hexdigest() != data["graph_sha256"]:
            raise ValueError("graph cache integrity mismatch")
        info = data["graph"]
        graph = DependencyGraph()
        graph.nodes = info["nodes"]
        graph.constructs = info["constructs"]
        for edge in info["edges"]:
            graph.edge(**edge)
        return graph, info["manifest"], True
    driver, compilation, report = compile_rtl(root, manifest)
    if report["errors"]:
        raise ValueError("RTL elaboration failed")
    graph = build(compilation, driver.sourceManager, root)
    if cache_key(root, config)[0] != key:
        raise ValueError("source snapshot changed during analysis")
    content = {"schema_version": 1, "manifest": report,
               "nodes": graph.nodes, "edges": graph.edges, "constructs": graph.constructs}
    encoded = json.dumps(content, sort_keys=True, separators=(",", ":"))
    data = {"key": key, "graph_sha256": hashlib.sha256(encoded.encode()).hexdigest(), "graph": content}
    # Atomic complete write; concurrent builders with the same key produce
    # equivalent content. No partial graph becomes available to readers.
    fd, temp = tempfile.mkstemp(prefix=".graph-", dir=cache)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream, separators=(",", ":"))
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)
    return graph, report, False
