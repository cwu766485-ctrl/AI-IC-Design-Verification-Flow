"""Audit nonfatal model-list timeouts and trial timing without exporting event text."""
import argparse
import json
from pathlib import Path
from tools.v15.trial_check import STAGES, data, read, check, number
from tools.v17.score import ORDER, PIN, audit, registration


def compute(trial):
    rows = audit(trial, *registration(trial, trial.parent/'export/projects.json'))
    closed = read(trial / 'closed.json')
    results = {}
    for row in rows:
        i, arm = row['case'], row['arm']
        rec = read(trial / ('pair-' + i + '.json'), closed[i])[arm]
        timeline = rec['timeline']
        check(set(timeline) == set(STAGES) and all(number(x) for x in timeline.values()), 'timeline')
        log = data(trial / (i+arm) / 'private/stderr.log').decode(errors='replace')
        warnings = log.count('failed to refresh available models')
        check(warnings == rec['model_catalog_warnings'], 'catalog warnings')
        results[i+arm] = dict(timeline=timeline, model_list_warnings=warnings)
    return dict(seal=PIN, rows=results,
                warning_projects=[i for i in ORDER if any(results[i+a]['model_list_warnings']
                                                            for a in ORDER[i])])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial', type=Path)
    print(json.dumps(compute(parser.parse_args().trial), indent=2, sort_keys=True))
