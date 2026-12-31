"""Evaluator-only attribution after selection. Do not emit source locations or repairs."""
import argparse
from collections import Counter
import json
from pathlib import Path

from tools.v14r2.spectrum import require
from tools.v14r2.isolation import digest, read
from tools.v14r5.packet import packet, sources
from tools.v161.edits import alternatives
from tools.v17.vocabulary import expansions


def key(edit):
    return edit['file'], edit['line'], edit['after'].strip()


def changed_lines(folder, reference, files):
    target = set()
    for f in files:
        a, b = [(d/f).read_text().splitlines() for d in (folder,reference)]
        require(len(a)==len(b), 'expected two line substitutions')
        target.update((f,n,y.strip()) for n,(x,y) in enumerate(zip(a,b,strict=True),1) if x.strip()!=y.strip())
    require(len(target)==2 and len({f for f,_,_ in target})==2, 'not cross-file')
    return target


def diagnose(target, vocabulary, tested, selected):
    singles = set().union(*(q for q in tested if len(q)==1))
    full = target <= vocabulary
    combined = target in tested
    covered = target <= singles
    require(not combined or (covered and full), 'non-nested proposal')
    if selected['passed']:
        stage = 'verified'
    elif not full:
        stage = 'outside_exact_vocabulary'
    elif not covered:
        stage = 'single_cutoff'
    elif not combined:
        stage = 'pair_cutoff'
    elif selected['status']=='AMBIGUOUS':
        stage = 'ambiguous'
    elif selected['status']=='UNIQUE':
        stage = 'extra_failed'
    else:
        stage = 'reference_not_passing'
    return dict(first=stage, exact_available=len(target & vocabulary),
                exact_singles=len(target & singles), exact_pair=combined)


def attribute(root, directory, scores):
    seal = read(directory/'seal.json')
    require(digest(directory/'seal.json')==scores['pin'] and
            set(seal['decisions'])==set(scores['rows']), 'unsealed')
    report = {}
    for uid, summary in scores['rows'].items():
        src = root/uid/'public'
        path = directory/(uid+'.json')
        require(digest(path)==seal['decisions'][uid], 'decisions changed')
        case = read(src/'case.json')
        record = read(path)
        require(packet(src)==record['inputs'], 'changed inputs')
        if 'error' in record:
            report[uid] = dict(error=record['error'])
            continue
        # No counterfactual reruns or feedback. Enumerate public syntax before looking at truth.
        old = {key(e['edit']) for e in alternatives(src,case)}
        vocab = old | {key(e['edit']) for e in expansions(src,case)}
        require(len(vocab)==record['pool'], 'vocabulary mismatch')
        target = changed_lines(src,root/uid/'private/rtl',sources(case))
        stages = dict(legacy_available=len(target & old))
        for cap in ('24','72'):
            hashes = record['decisions']['joint'][cap]['attempts']
            tried = [{key(e) for e in record['results'][h]['edits']} for h in hashes]
            stages[cap] = diagnose(target,vocab,tried,summary['arms']['joint_'+cap])
        report[uid] = stages
    counts = {cap:dict(Counter(row[cap]['first'] if cap in row else 'error'
                              for row in report.values())) for cap in ('24','72')}
    return dict(pin=scores['pin'], representations=report, counts=counts)


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('root','directory','scores'):
        p.add_argument(name,type=Path)
    args = p.parse_args()
    print(json.dumps(attribute(args.root,args.directory,read(args.scores)),sort_keys=True,indent=2))
