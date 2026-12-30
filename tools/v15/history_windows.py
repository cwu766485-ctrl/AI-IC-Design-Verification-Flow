"""Recheck a fixed 32-checkpoint window and quantify header/delta cost on R5/R6."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from tools.v14r6 import observe as ob
from tools.v15 import windows
from tools.v15.evaluate import DOCS, require


def summarize(traces, report):
    rows = []
    for task in report['rows']:
        batch, uid = task['batch'], task['case']
        raw = (traces/f'{batch}-{uid}.json').read_bytes()
        require(sha256(raw).hexdigest() == task['trace_sha'], 'trace mismatch')
        trace = json.loads(raw)
        case = json.loads((DOCS/batch/'public'/uid/'case.json').read_bytes())
        first = ob.failures(case['expected'], trace)[0]
        require(first == task['first_mismatch'], 'first mismatch drift')
        start = max(0, first-8)
        indices = list(range(start, min(len(trace['values']), start+32)))
        original = ob.table(case, trace)
        lines = original.splitlines(keepends=True)
        plain = lines[0]+''.join(lines[i+1] for i in indices)
        selected = windows.select(original, indices)
        packed = windows.pack(selected)
        restored = ''.join('\t'.join(r)+'\n' for r in windows.unpack(packed))
        require(restored == plain, 'non-reversible encoding')
        a, b = len(plain.encode()), len(packed.encode())
        if b <= ob.PAGE_BYTES:
            require(windows.window(original, indices) == packed, 'CLI window mismatch')
        rows.append(dict(batch=batch, case=uid, repo=task['repo'], start=start,
                         count=len(indices), columns=len(selected[0]), exact=restored == plain,
                         tsv_bytes=a, packed_bytes=b, tsv_over=a > ob.PAGE_BYTES,
                         packed_over=b > ob.PAGE_BYTES))
    totals = {k: sum(r[k] for r in rows)
              for k in ('tsv_bytes','packed_bytes','exact','tsv_over','packed_over')}
    totals['smaller'] = sum(r['packed_bytes'] < r['tsv_bytes'] for r in rows)
    totals['byte_reduction'] = 1 - totals['packed_bytes']/totals['tsv_bytes']
    return dict(rows=rows, total=totals)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--traces', required=True, type=Path)
    parser.add_argument('--history', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.traces, json.loads(args.history.read_bytes())),
                     sort_keys=True, indent=2))
