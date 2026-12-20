"""Post-freeze diagnostics only. Rebuild the pre-budget index from public RTL."""
from pathlib import Path

from runtime.hardware_debug import HardwareDebug
from runtime.phase16 import read
from tools.v12.offline import write
from tools.v12.transfer.localize import checker_binding, priorities, recover


def inspect(root):
    config = read(root / "config.json")
    if "waveform" in config:
        return None
    debug = HardwareDebug(root, config)
    binding = checker_binding(debug)
    if not binding:
        return {"support": [], "wait_seed": None}
    wait, request, _ = binding
    support, _ = priorities(recover(debug), wait, request)
    return {"support": sorted(support), "wait_seed": wait in debug.seeds}


if __name__ == "__main__":
    packets = Path("/packets")
    rows = {n: inspect(packets / n) for n in sorted(read(packets / "public.json"))}
    write(Path("/output/frontier.json"), rows)
