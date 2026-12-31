"""Measure actual search expansion at fixed budgets from the sealed, redacted ledgers."""
from collections import Counter
import csv
import io
import json

from tools.v110.replica.recount import ROOT, STUDIES, ledger, read
from tools.v17.stats import check


def measured(arm):
    """Count a distinct source tree once, not once per candidate spelling."""
    return {t['tree']: t['errors'] for t in arm.get('trials', [])
            if t['status'] in ('FAIL', 'PASS')}


def contrast(old, new):
    a, b = measured(old), measured(new)
    check(all(a[k] == b[k] for k in a.keys() & b.keys()), 'inconsistent simulation for same RTL')
    additions = b.keys() - a.keys()
    gains = sum(b[k] == 0 for k in additions)
    selected = new.get('tree')
    if 'error' in new:
        reason = new['error']
    elif new['status'] == 'AMBIGUOUS':
        reason = 'TIED_MINIMUM'
    elif new['status'] == 'UNKNOWN':
        reason = 'NO_PUBLIC_PASS' if b else 'NO_VALID_RUN'
    elif not new['passed']:
        reason = 'FAILED_EXTRA'
    else:
        reason = 'VERIFIED'
    return dict(valid_old=len(a), valid_new=len(b), only_new=len(additions),
                only_old=len(a.keys()-b.keys()), only_new_public_pass=gains,
                selected_new_tree=int(selected in additions),
                verified_new_tree=int(new.get('passed',False) and selected in additions),
                best_old_bits=min(a.values(),default=None),
                best_new_bits=min(b.values(),default=None), outcome=reason)


def diagnose(root=ROOT):
    pins = read(root/'pins.json')
    s = io.StringIO()
    writer = None
    counts = {}
    for tag, (keys, _, _) in STUDIES.items():
        for cap in ('24', '192'):
            totals = Counter()
            outcomes = Counter()
            for key in keys:
                rows, names = ledger(key, pins, root)
                for uid, row in sorted(rows.items()):
                    arms = row.get('arms', {})
                    report = contrast(arms.get('legacy'+cap, row), arms.get('rebuild'+cap, row))
                    item = dict(study=tag, cap=cap, project=names[uid], **report)
                    if writer is None:
                        writer = csv.DictWriter(s, fieldnames=item.keys(), lineterminator='\n')
                        writer.writeheader()
                    writer.writerow(item)
                    outcomes[report['outcome']] += 1
                    for k, v in report.items():
                        if k != 'outcome' and not k.startswith('best_'):
                            totals[k] += v
            counts.setdefault(tag, {})[cap] = dict(totals, outcomes=dict(outcomes))
    return counts, s.getvalue()


if __name__ == '__main__':
    summary, rows = diagnose()
    check(summary == read(ROOT/'diagnostics.json') and rows == (ROOT/'diagnostics.csv').read_text(),
          'search diagnostics drift')
    print(json.dumps(summary, sort_keys=True))
