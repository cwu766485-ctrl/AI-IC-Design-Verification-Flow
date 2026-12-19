"""Build or query a locally stored RTL dependency graph."""
import argparse
import json
from pathlib import Path

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.graph_store import DependencyGraph
from runtime.hardware.rtl_ast import compile_rtl


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    build = sub.add_parser("build")
    build.add_argument("root", type=Path)
    build.add_argument("compile_config", type=Path,
                       help="JSON: argv, top, rtl_files, optional parameters and timescale")
    build.add_argument("--output", type=Path, required=True)
    query = sub.add_parser("ancestors")
    query.add_argument("graph", type=Path)
    query.add_argument("signal")
    query.add_argument("--depth", type=int, default=3)
    args = parser.parse_args()
    if args.action == "ancestors":
        print(json.dumps(DependencyGraph.load(args.graph).ancestors(args.signal, args.depth), indent=2))
        return
    from runtime.hardware.signal_dependency import build as build_graph
    config = json.loads(args.compile_config.read_text())
    manifest = CompileManifest.from_vcs(args.root, **config)
    driver, compilation, report = compile_rtl(args.root, manifest)
    if report["errors"]:
        print(json.dumps(report, indent=2))
        raise SystemExit(1)
    graph = build_graph(compilation, driver.sourceManager, args.root)
    graph.write(args.output, report)
    print(json.dumps({"errors": report["errors"], "diagnostics": len(report["diagnostics"]),
                      "nodes": len(graph.nodes), "edges": len(graph.edges),
                      "constructs": len(graph.constructs)}))


if __name__ == "__main__":
    main()
