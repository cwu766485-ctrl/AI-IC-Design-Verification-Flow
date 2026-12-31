"""Evaluator only. Compare the original frozen vocabulary to reference digests after selection."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet, sources, identity
from tools.v161.audit import DOC, inspect, read
from tools.v161.edits import alternatives
from tools.v161.repair import _render


def tree_after(contents, hashes, edit):
    name = edit['file']
    changed = _render(contents[name], [edit])
    return sha256(encoded({**hashes, name: sha256(changed).hexdigest()})).hexdigest()


def compare(folder, decision, checks):
    seal = packet(folder)
    require(seal == decision['inputs'], 'public source drift')
    case = read(folder / 'case.json')
    pool = alternatives(folder, case)
    require(len(pool) == decision['count'], 'vocabulary drift')
    baseline = identity(folder)
    goal = checks['public_fixed']['tree']
    require(baseline == checks['public_original']['tree'] == checks['private_original']['tree']
            and baseline != goal == checks['private_fixed']['tree'], 'fixture identity')
    hashes = {f: seal[f] for f in sources(case)}
    contents = {f: (folder / f).read_bytes().decode() for f in hashes}
    matches = set()
    rejected = 0
    for i, row in enumerate(pool):
        tested = decision['candidates'].get(str(i))
        if tested:
            require(tested['edit'] == row['edit'], 'order drift')
        try:
            tree = tree_after(contents, hashes, row['edit'])
        except ValueError:
            rejected += 1
            require(not tested or tested['result']['status'] == 'REJECTED', 'binding drift')
            continue
        if tested and 'tree' in tested['result']:
            require(tested['result']['tree'] == tree, 'tree drift')
        if tree == goal:
            matches.add(i)
    require(packet(folder) == seal, 'public source changed')
    return dict(count=len(pool), rejected=rejected, exact_tree_found=bool(matches),
                exact_tree_tried={s: bool(matches.intersection(c['tried']))
                                  for s, c in decision['choices'].items()})


def evaluate(cohort, public, selected):
    report = read(DOC / (cohort + '.json'))
    require(inspect(report, selected) == read(DOC / (cohort + '-audit.json'))['details'],
            'audit drift')
    fresh = read(DOC / 'precheck.json')
    rows = {}
    for key in report['rows']:
        if cohort == 'external':
            checks = fresh[key]['checks']
        else:
            batch, index = key.split('-')
            checks = read(DOC.parent / 'v1.4' / batch / f'preflight-{index}.json')['checks']
        rows[key] = compare(public / key / 'public', read(selected / (key + '.json')), checks)
    return dict(scope='post_selection_exact_source_only', seal=report['seal'], rows=rows,
                pools=sum(x['count'] for x in rows.values()),
                exact=sum(x['exact_tree_found'] for x in rows.values()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cohort', choices=('external', 'history'))
    parser.add_argument('public', type=Path)
    parser.add_argument('selected', type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.cohort, args.public, args.selected), indent=2, sort_keys=True))
