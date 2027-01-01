"""Submit source-bound candidate edits to the local public simulation gateway."""

import json
import sys
import time
import uuid
from pathlib import Path


def main():
    exchange = Path(__file__).resolve().parent / "exchange"
    key = uuid.uuid4().hex
    request = exchange / f"{key}.request"
    pending = exchange / f"{key}.upload"
    data = json.loads(Path(sys.argv[1]).read_text())
    pending.write_text(json.dumps(data))
    pending.rename(request)
    reply = exchange / f"{key}.reply"
    for _ in range(400):
        if reply.is_file():
            print(reply.read_text())
            return
        time.sleep(0.1)
    raise SystemExit("Public verifier timed out")


if __name__ == "__main__":
    main()
