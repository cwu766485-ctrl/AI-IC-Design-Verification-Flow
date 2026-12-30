"""Verify redacted V1.5 receipts locally with Python. Never execute a model or RTL."""
from collections import Counter
import csv
from hashlib import sha256
import importlib.util
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
PIN = 'ca5264cd9eb9a63ef46ef1b085f49513ee48b532de8afde250b5dcc809a5b0a3'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(name):
    return json.loads((HERE/name).read_bytes())


def file_sha(name):
    return sha256((HERE/name).read_bytes()).hexdigest()


def run():
    require(file_sha('seal.json') == PIN, 'unexpected plan')
    for name, expected in read('seal.json').items():
        require(Path(name).name == name and file_sha(name) == expected, 'seal drift')
    plan = read('plan.json')
    require(plan['projects'] == file_sha('projects.json') and
            plan['common_prompt_sha'] == file_sha('common-task.txt') and
            plan['selection'] == (HERE/'PROTOCOL.md').read_text(), 'registration drift')
    tests = read('tests.json')
    require(tests['passed'] == tests['total'] == 1086 and tests['v15_passed'] == 51
            and tests['skipped'] == tests['errors'] == tests['failures'] == 0, 'tests changed')
    report = read('comparison.json')
    require(report['seal'] == PIN and report['distinct_sessions'] == 12, 'incomplete batch')
    script = HERE/'trial_check.py'
    if not script.exists():
        script = HERE.parents[1]/'tools/v15/trial_check.py'
    spec = importlib.util.spec_from_file_location('recount', script)
    audit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit)
    summary = audit.summarize(report['sessions'])
    require(summary == report['summary'], 'summary mismatch')
    with (HERE/'sessions.csv').open(newline='') as f:
        entries = list(csv.DictReader(f))
    for item, entry in zip(report['sessions'], entries, strict=True):
        require(all(entry[k] == str(item[k]) for k in entry), 'CSV mismatch')
        require(read('projects.json')[item['case']]['repo'] == item['repository'], 'wrong case')
    synthesis = read('challenge.json')
    require(synthesis['generator_sha256'] == plan['generator'] and
            set(synthesis['seeds']) == {'0x15a77', '0x15b88'}, 'wrong challenge')
    for seed, block in synthesis['seeds'].items():
        rows = block['rows']
        require(len(rows) == 48 and len({x['id'] for x in rows}) == 48
                and len({x['family'] for x in rows}) == 8 and
                set(Counter((x['fault'], x['anonymous']) for x in rows).values()) == {1}
                and len({x['fault'] for x in rows}) == 24, 'incorrect pairing')
        require(all(r['stage'] == 'complete' and r['observations_match']
                    and r['failures'] > 0 and r['reference_failures'] == 0
                    and r['window']['exact'] for r in rows), 'fixture or roundtrip error')
        for field in ('tsv_bytes','packed_bytes','exact'):
            require(sum(r['window'][field] for r in rows) == block['total']['window'][field],
                    'synthetic window totals drift')
        check_delivery(block)
    history = read('history.json')
    require(len(history['rows']) == 12 and len({r['repo'] for r in history['rows']}) == 12,
            'missing historical task')
    check_delivery(history)
    windows = read('windows.json')
    require([r['repo'] for r in windows['rows']] == [r['repo'] for r in history['rows']],
            'wrong window pairing')
    for field in ('tsv_bytes','packed_bytes','exact','tsv_over','packed_over'):
        require(windows['total'][field] == sum(r[field] for r in windows['rows']),
                'historical window totals drift')
    print('Verified sealed inputs, receipt arithmetic, paired coverage and window totals.')
    print(json.dumps(summary['cohort'], indent=2))


def check_delivery(block):
    for version in ('v15','r6'):
        for field in ('first_correct','verified_lines','citation_errors','hits','bytes'):
            require(sum(r[version][field] for r in block['rows']) == block['total'][version][field],
                    'delivery totals drift')


if __name__ == '__main__':
    run()
