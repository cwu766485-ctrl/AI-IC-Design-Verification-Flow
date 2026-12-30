"""Post-study observations about packet coverage and CLI traffic. No token estimates."""
from hashlib import sha256
from pathlib import Path
import json
import sys


def read(p):
    return json.loads(p.read_bytes())


def inspect(archive):
    records = {}
    for i, schedule in read(archive/'trial/plan.json')['order'].items():
        included = read(archive/i/'selection.json')['lines']
        controls = read(archive/i/'precheck.json')
        row = {k:controls[k] for k in ('bytes','full_bytes','mode','truncated','included','probes','changed_probes')}
        for arm in schedule:
            base = archive/'trial'/(i+arm)
            p = base/'private'
            trace = (base/'work/bundle/input/trace.tsv').read_bytes()
            events = (p/'events.jsonl').read_bytes()
            receipt = read(base/'receipt.json')
            if sha256(events).hexdigest() != receipt['event_sha']:
                raise ValueError('event digest')
            items = [e['item'] for e in map(json.loads, events.splitlines())
                     if e['type']=='item.completed' and e['item']['type']=='command_execution']
            outputs = [(c.get('aggregated_output') or '').encode() for c in items]
            edits = read(p/'answer.json')['edits'] if receipt['bound'] else []
            row[arm] = dict(edited_rows=len(edits),
                edits_present_in_precomputed_brief=sum(e['line'] in included.get(e['file'],[]) for e in edits),
                trace_bytes=len(trace), trace_lines=len(trace.splitlines()),
                trace_mentioned=sum('trace.tsv' in c.get('command','') for c in items),
                complete_trace_in_one_command=sum(trace in o for o in outputs),
                logged_command_bytes=sum(map(len,outputs)),
                max_logged_command_bytes=max(map(len,outputs),default=0),
                preparation_seconds=receipt['preparation_seconds'],
                receipt_minus_last_event_file_seconds=round(
                    (base/'receipt.json').stat().st_mtime-(p/'events.jsonl').stat().st_mtime,3))
        records[i]=row
    return records


if __name__ == '__main__':
    print(json.dumps(inspect(Path(sys.argv[1])),sort_keys=True,indent=2))
