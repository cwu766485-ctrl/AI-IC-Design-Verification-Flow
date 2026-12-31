"""Replay synthetic RTL batches in reverse instance order. Read-only verification.

All executable HDL comes from the pinned generator, never from the audit target.
The receipt contains counts and hashes only, with no per-fault oracle attached.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from tools.v16 import corpus as c


def read_record(path, expected):
    raw = path.read_bytes()
    c.check(sha256(raw).hexdigest() == expected, 'fingerprint mismatch')
    return json.loads(raw)


def verify(root, seal):
    index = read_record(root/'manifest.json', seal)
    parts = c.partitions()
    split = {name: group for group, names in parts.items() for name in names}
    expected = c.PER_FAMILY * len(split)
    c.check(index['generator_sha'] == c.digest(Path(c.__file__).read_bytes())
            and index['design_sha'] == c.digest(Path(c.__file__).with_name('corpus_designs.py').read_bytes())
            and index['seed'] == c.SEED and index['checkpoints'] == c.CYCLES
            and index['split_sha'] == c.SPLIT_SHA, 'method changed')
    c.check([r['family'] for r in index['families']] == list(split), 'family order')
    c.check(len({r['id'] for r in index['samples']}) == len(index['samples']) == 2*expected,
            'invalid sample index')
    samples = iter(index['samples'])
    counts, kinds = Counter(), Counter()
    sites, tokens, shapes, signatures, observed = set(), set(), set(), set(), set()
    for receipt in index['families']:
        name = receipt['family']
        rows = c.equations(name)
        audit = read_record(root/'audit'/f'{name}.json', receipt['audit_sha'])
        stimuli = c.stimulus(name)
        vectors = b''.join(map(bytes, stimuli))
        golden = c.emit(rows)
        c.check(audit['family'] == name and audit['stimulus_sha'] == c.digest(vectors)
                and audit['clean_sha'] == c.digest(golden.encode()), 'bad family binding')
        edits = c.mutations(name, rows)
        sources = [golden, *(c.emit(mutant) for mutant, _ in edits)]
        c.check(len(sources) == c.CANDIDATES+1 == receipt['paired_instances'], 'edit count')
        aliases = c.aliases(name, rows)
        named = c.simulate(rows, sources[::-1], stimuli, {})[::-1]
        anon = c.simulate(rows, sources[::-1], stimuli, aliases)[::-1]
        c.check(named == anon, 'sampled renaming mismatch')
        clean = bytes(row[-1] for row in named[0])
        c.check(audit['clean_response_sha'] == c.digest(clean), 'unknown reference')
        canonical = {n: f'v{i}' for i, n in enumerate(aliases)}
        seen, approved = set(), 0
        totals = Counter()
        for j, (entry, (mutant, info)) in enumerate(zip(audit['candidates'], edits, strict=True), 1):
            raw = named[j]
            actual = bytes(row[-1] for row in raw)
            mismatch = [i for i, (a,b) in enumerate(zip(actual,clean,strict=True)) if a != b]
            first = mismatch[0] if mismatch else None
            status = ('no_mismatch' if not mismatch else 'duplicate_response' if actual in seen
                      else 'above_quota' if approved >= c.PER_FAMILY else 'accepted')
            seen.add(actual)
            totals[status] += 1
            pair = c.digest((name+'/'+sources[j]).encode())[:24]
            c.check(entry == dict(index=j, pair=pair, status=status, first=first,
                                  response_sha=c.digest(actual), rtl_sha=c.digest(sources[j].encode()),
                                  **info), 'screen changed')
            if status != 'accepted':
                continue
            approved += 1
            kinds[info['edit']] += 1
            shapes.add(c.digest(c.rename(sources[j], canonical).encode()))
            signatures.add(c.digest(vectors+clean+actual))
            observed.add(c.digest(actual))
            changed = [i for i, (a,b) in enumerate(zip(golden.splitlines(), sources[j].splitlines(),
                                                        strict=True), 1) if a != b]
            c.check(changed == [info['line']], 'nonlocal mutation')
            sites.add((name, changed[0]))
            tokens.add((name, changed[0], info['column']))
            col = next(i for i, row in enumerate(rows) if row[0] == info['target'])
            times = [i for i, r in enumerate(raw) if r[col] != named[0][i][col]]
            c.check(times and times[0] <= first, 'no divergent writer')
            for variant, mapping in (('named', {}), ('anonymous', aliases)):
                record = next(samples)
                uid = c.digest((pair+'/'+variant).encode())[:24]
                c.check((record['family'], record['pair'], record['variant'], record['id'])
                        == (name, pair, variant, uid), 'cross-family or unpaired record')
                pub = read_record(root/'public'/f'{uid}.json', record['public_sha'])
                truth = read_record(root/'oracle'/f'{uid}.json', record['oracle_sha'])
                c.check(pub == c.public(mutant, mapping, stimuli, list(clean), raw), 'public replay')
                target = mapping.get(info['target'], info['target'])
                c.check(truth == dict(target=target, line=changed[0], changed=times, first=first),
                        'incorrect oracle')
        c.check(approved == c.PER_FAMILY and totals == receipt['counts'], 'selection drift')
        counts.update(totals)
    c.check(len(shapes) == len(signatures) == expected, 'duplicate normalized RTL or full trace')
    return dict(manifest_sha=seal, generator_sha=index['generator_sha'],
                design_sha=index['design_sha'], split_sha=index['split_sha'],
                tool=subprocess.check_output(['iverilog', '-V'], text=True).splitlines()[0],
                faults_by_partition={k: len(v)*c.PER_FAMILY for k,v in parts.items()},
                candidate_status=dict(counts), edits=dict(kinds), statement_sites=len(sites),
                operand_or_operator_sites=len(tokens), normalized_mutant_sources=len(shapes),
                distinct_input_expected_observed=len(signatures), distinct_observed_only=len(observed),
                presentations=2*expected, checkpoints_per_design=c.CYCLES,
                replay_batches=2*len(split), replay_instances=2*len(split)*(c.CANDIDATES+1),
                replay_order='reversed', mismatches=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--seal', required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.root, args.seal), indent=2, sort_keys=True))
