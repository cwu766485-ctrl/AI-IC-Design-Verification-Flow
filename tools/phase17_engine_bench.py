"""Post-trial 2x2 cold analysis timing. No model, solution, scoring key or EDA."""
import argparse
import gc
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from runtime import waveform
from runtime.hardware import graph_cache
from runtime.hardware_debug import HardwareDebug
from runtime.localization import obligation_trace
from runtime.phase17 import read, sha
from tools.efficient import fast_graph, fast_vcd
from tools.efficient.brief import fingerprints, initial, View


def bench(packet, config, cache, graph, vcd):
    graph_fn = fast_graph.load_or_build if graph else graph_cache.load_or_build
    vcd_fn = fast_vcd.read_vcd if vcd else waveform.read_vcd
    with (patch.object(graph_cache, "load_or_build", graph_fn),
          patch.object(waveform, "read_vcd", vcd_fn),
          patch.object(obligation_trace, "read_vcd", vcd_fn)):
        gc.collect()
        cpu = time.process_time()
        wall = time.monotonic()
        debug = HardwareDebug(packet, config, cache_dir=cache)
        raw = initial(debug)
        elapsed = time.monotonic()-wall
        cpu_time = time.process_time()-cpu
    files = list(cache.glob("*.json"))
    if len(files) != 1 or debug.analysis_breakdown["ast_graph_cache_hit"]:
        raise ValueError("expected a cold build")
    return {"fast_graph": graph, "fast_vcd": vcd, "wall":round(elapsed,3),
            "process_cpu":round(cpu_time,3), "breakdown":debug.analysis_breakdown,
            "graph_file_sha256":sha(files[0]), **fingerprints(View(debug,raw))}


def run(root):
    # Only D arms actually attempted in this completed campaign.
    summary = read(root/"campaign-summary.json")
    tasks = {t["challenge_id"]:t for t in read(root/"tasks.json") if t["split"]=="development"}
    observations = []
    for attempt in summary["attempts"]:
        if attempt["arm"] != "D" or attempt["model_attempted"] is not True:
            continue
        name = attempt["task"]
        pair = root/(name+"-r1")
        packet = pair/"trial/packet"
        binding = read(pair/"delivery.json")
        config = Path(tasks[name]["hardware_config"])
        if sha(packet/"challenge.json") != binding["packet"] or sha(config)!=binding["config"]:
            raise ValueError("unregistered inputs")
        rows = []
        for graph,vcd in ((False,False),(True,False),(False,True),(True,True)):
            with TemporaryDirectory() as tmp:
                row = bench(packet,read(config),Path(tmp),graph,vcd)
            if (any(row[k]!=binding["hardware"][k] for k in ("ranking_sha256","initial_sha256"))
                    or rows and row["graph_file_sha256"] != rows[0]["graph_file_sha256"]):
                raise ValueError("graph, rank or E5 changed")
            rows.append(row)
        observations.append({"task":name, "cold":rows})
    return {"observations":observations, "model_sessions":0,
            "scope":"one cold graph per cell, through raw E5 construction, no CLI, no EDA"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    print(json.dumps(run(parser.parse_args().root.resolve()),indent=2))
