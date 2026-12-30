"""Second accounting pass over local R5 receipts. No network, model or simulator."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

SEAL = 'e8f577bcfccc29782fbd6eeaad9af957bf24e68083f78674e020097ba1dc6c81'


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def summarize(archive):
    trial = archive/'trial'
    plan = read(trial/'plan.json')
    require(digest(trial/'seal.json') == SEAL, 'invalid freeze')
    require(digest(archive/'experiment.py') == plan['coordinator'], 'coordinator drift')
    for name, expected in read(trial/'seal.json').items():
        require(digest(trial/name) == expected, 'protocol drift')
    closed = read(trial/'closed.json')
    require(closed.keys() == plan['order'].keys() and len(closed) == 6, 'incomplete')
    seen = set()
    projects = {}
    for i, schedule in plan['order'].items():
        base = archive/i
        for name, expected in plan['inputs'][i].items():
            require(digest(base/name) == expected, 'fixture drift')
        fixture = read(base/'receipt.json')
        repo = fixture.get('repo') or fixture['repository']
        pre = read(base/'precheck.json')
        selection = read(base/'selection.json')['lines']
        require(digest(trial/('pair-'+i+'.json')) == closed[i], 'pair changed')
        pair = read(trial/('pair-'+i+'.json'))
        require(pair['A']['public_inputs'] == pair['D']['public_inputs'], 'unequal files')
        info = dict(repository=repo, parent=fixture['parent'], fix=fixture['fix'], order=schedule)
        for side in schedule:
            raw = pair[side]
            path = trial/(i+side)
            private = path/'private'
            rec = read(path/'receipt.json')
            require(all(raw[k] == v for k, v in rec.items()), 'receipt changed')
            require(rec['seal'] == SEAL and rec['isolation']['status'] == 'PASS'
                    and rec['metered'] and rec['intact'] and rec['exit_code'] == 0, 'eligibility')
            require(digest(private/'events.jsonl') == rec['event_sha'], 'event changed')
            events = list(map(json.loads, (private/'events.jsonl').read_bytes().splitlines()))
            require(len(events) == rec['event_count'], 'missing event')
            ids = [e['thread_id'] for e in events if e['type'] == 'thread.started']
            require(ids == [rec['session_id']] and ids[0] not in seen, 'reused session')
            seen.update(ids)
            done, = [e['usage'] for e in events if e['type'] == 'turn.completed']
            a, c, o = [done[k] for k in ('input_tokens', 'cached_input_tokens', 'output_tokens')]
            require((a, c, o) == (rec['input_tokens'], rec['cached_input_tokens'], rec['output_tokens'])
                    and 0 <= c <= a and o >= 0, 'inconsistent usage')
            commands = [e['item'] for e in events if e['type'] == 'item.completed'
                        and e['item']['type'] == 'command_execution']
            require(len(commands) == rec['tool_calls'], 'unknown tool')
            sim = rec['simulation_count']
            require(sim == 1+int(rec['bound']), 'wrong simulation budget')
            eligible = (a+o <= 500000 and len(commands) <= 50 and sim <= 2
                        and rec['end_to_end_seconds'] <= 600 and not rec['budget_violation'])
            require(eligible == rec['eligible'], 'budget')
            edits = read(private/'answer.json')['edits'] if rec['bound'] else []
            result = {}
            for key, ref in [('public', 'public_fixed'), ('extra', 'private_fixed')]:
                val = raw.get(key, {})
                if not val or 'error' in val:
                    result[key] = val.get('error', 'NO_PATCH')
                else:
                    control = pre['checks'][ref]
                    require(val['checked'] == control['checked'], 'denominator')
                    require((val['failures'] == 0) == (val['outcomes'] == control['outcomes']), 'outcomes')
                    result[key] = val['failures'] if val['width'] == control['width'] else 'WIDTH'
            passed = eligible and rec['bound'] and all(v == 0 for v in result.values())
            require(passed == raw['tests_pass'], 'incorrect verdict')
            info[side] = dict(input=a, cached=c, uncached=a-c, output=o, total=a+o,
                tools=len(commands), nonzero=sum(x.get('exit_code') != 0 for x in commands),
                seconds=rec['end_to_end_seconds'], preparation=rec['preparation_seconds'],
                prompt_bytes=rec['prompt_bytes'], catalog_warnings=rec['model_catalog_warnings'],
                simulations=sim, eligible=eligible, bound=rec['bound'], passed=passed, failures=result,
                edited=len(edits), edits_in_brief=sum(e['line'] in selection.get(e['file'], []) for e in edits),
                candidate=raw.get('candidate'), receipt_sha256=digest(path/'receipt.json'),
                events_sha256=rec['event_sha'], reference_match=raw.get('matches_reference', False))
        projects[i] = info
    require(len(seen) == len(list(trial.glob('*/private/attempt.json'))) == 12, 'session count')
    return dict(seal=SEAL, closed_sha256=digest(trial/'closed.json'), sessions=len(seen), projects=projects)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    print(json.dumps(summarize(parser.parse_args().archive), sort_keys=True, indent=2))
