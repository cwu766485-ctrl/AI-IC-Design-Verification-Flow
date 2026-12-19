"""Local trusted hardware evidence CLI for exploratory offline analysis."""
import argparse
import json
from pathlib import Path
import sys

from runtime.hardware_debug import HardwareDebug
from runtime.localization.obligation_trace import MODES as obligation_modes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("config", type=Path)
    parser.add_argument("--requests", type=Path, help="JSON array of high-level evidence queries")
    parser.add_argument("--output", type=Path, help="new file for compact replies")
    parser.add_argument("--ranking-mode",choices=[f"R{i}" for i in range(12)]+sorted(obligation_modes)+["single_temporal","R11_local","R11_contrast","R10_fixed_no_transaction","R10_fixed_no_checker"])
    parser.add_argument("--graph-cache",type=Path)
    parser.add_argument("--evidence-mode",choices=[f"E{i}" for i in range(6)]+["E4-trace"])
    parser.add_argument("--seed-limit",type=int,choices=range(1,25))
    parser.add_argument("--no-dynamic-control",action="store_true")
    args = parser.parse_args(argv)
    config=json.loads(args.config.read_text())
    if args.ranking_mode:config["ranking_mode"]=args.ranking_mode
    if args.evidence_mode:config["evidence_mode"]=args.evidence_mode
    if args.seed_limit:config["seed_limit"]=args.seed_limit
    if args.no_dynamic_control:config["dynamic_control"]=False
    session = HardwareDebug(args.packet, config, cache_dir=args.graph_cache)
    requests = json.loads(args.requests.read_text()) if args.requests else [
        {"action": "investigate"}]
    replies = [session.query(request) for request in requests]
    if args.output:
        with args.output.open("x") as stream:
            json.dump(replies, stream, ensure_ascii=False, indent=2)
    else:
        print(json.dumps(replies, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
