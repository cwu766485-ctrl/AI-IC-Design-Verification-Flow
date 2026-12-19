#!/usr/bin/env python3
"""Agent-side request client. Commands are handled by the trusted runtime."""
import json
import os
from pathlib import Path
import sys
import time
import uuid


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in {"analyze", "evidence", "expand", "validate", "submit", "investigate", "batch", "state", "estimate"}:
        sys.exit("usage: aicflow investigate|batch|state|estimate|analyze|evidence|expand|validate|submit [JSON arguments]")
    root = Path(__file__).resolve().parent / "exchange"
    action = sys.argv[1]
    request = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    request["action"] = action
    identifier = uuid.uuid4().hex
    pending = root / ("pending-" + identifier)
    pending.write_text(json.dumps(request))
    os.rename(pending, root / ("evidence-request-" + identifier))
    reply = root / ("evidence-reply-" + identifier)
    for _ in range(3000):
        if reply.exists():
            print(reply.read_text())
            return
        time.sleep(.2)
    sys.exit("trusted runtime request timeout")


if __name__ == "__main__":
    main()
