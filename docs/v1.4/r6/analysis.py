"""Secondary comparisons. No additional model calls, no changes to the frozen metrics."""
from pathlib import Path
import json
from statistics import median

base = Path(__file__).resolve().parent
def read(file):
    return json.loads((base/file).read_bytes())

def ratio(a, d):
    return round(100 * (a-d)/a, 4) if a else None


def calculate():
    projects = read('sessions.json')['projects']
    diag = read('diagnostics.json')
    replay = read('replay.json')
    assert len(projects)==6 and projects.keys()==diag.keys()==replay.keys()
    data={}
    for i,p in projects.items():
        a,d = p['A'],p['D']
        q = replay[i]['parent']
        assert q['observer_verified'] and q['brief_bytes']==diag[i]['bytes']
        assert q['complete_tsv_bytes']==diag[i]['A']['trace_bytes']==diag[i]['D']['trace_bytes']
        data[i] = dict(repository=p['repository'],
             first=q['first'],compared=q['passing_contrast'],probes=diag[i]['probes'],
             changed_probes=q['changed_probes'],
             page_bytes=q['window_bytes'],complete_tsv=q['complete_tsv_bytes'],
             offline_page_saving_pct=ratio(q['complete_tsv_bytes'],q['window_bytes']),
             interaction_bytes={k:diag[i][k]['logged_command_bytes'] for k in 'AD'},
             command_return_saving_pct=ratio(diag[i]['A']['logged_command_bytes'],
                                             diag[i]['D']['logged_command_bytes']),
             identical_patches=a['bound'] and d['bound'] and a['candidate']==d['candidate'],
             verified_repair={k:p[k]['passed'] for k in 'AD'})
    a,d = [sum(x['interaction_bytes'][k] for x in data.values()) for k in 'AD']
    page = sum(x['page_bytes'] for x in data.values())
    total = sum(x['complete_tsv'] for x in data.values())
    return dict(projects=data, aggregate=dict(logged_A=a,logged_D=d,
        logged_saving_pct=ratio(a,d),complete_tsv_bytes=total,five_record_bytes=page,
        median_page_saving_pct=median(x['offline_page_saving_pct'] for x in data.values()),
        offline_page_saving_pct=ratio(total,page),
        logged_return_lower=sum(x['interaction_bytes']['D']<x['interaction_bytes']['A']
                                for x in data.values())),
        limits='Post hoc diagnostic only. Returned bytes exclude prompts and cannot estimate measured token usage, wall time, or monetary cost. Successful patches cover the original first failure within the same test only.')

if __name__ == '__main__':
    print(json.dumps(calculate(), sort_keys=True, indent=2))
