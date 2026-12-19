"""Local trusted hardware evidence CLI for exploratory offline analysis."""
import argparse
import json
from pathlib import Path
import sys

from runtime.hardware_debug import HardwareDebug


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("config", type=Path)
    parser.add_argument("--requests", type=Path, help="JSON array of high-level evidence queries")
    parser.add_argument("--output", type=Path, help="new file for compact replies")
    args = parser.parse_args(argv)
    session = HardwareDebug(args.packet, json.loads(args.config.read_text()))
    requests = json.loads(args.requests.read_text()) if args.requests else [
        {"action": "analyze"}, {"action": "evidence", "level": "L1"}]
    replies = [session.query(request) for request in requests]
    if args.output:
        with args.output.open("x") as stream:
            json.dump(replies, stream, ensure_ascii=False, indent=2)
    else:
        print(json.dumps(replies, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
