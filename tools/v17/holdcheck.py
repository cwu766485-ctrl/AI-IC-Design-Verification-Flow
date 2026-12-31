"""Secondary, evaluator-only validation of unchanged submissions on a new fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read
from tools.v14r2.spectrum import require, encoded
from tools.v14r5.packet import identity, measure, sources
from tools.v161.repair import validation
from tools.v17.score import ORDER, PIN, audit, registration


def run_case(source, fixture):
    with TemporaryDirectory() as tmp:
        target = Path(tmp) / 'design'
        shutil.copytree(source, target)
        before = identity(target)
        case = read(target / 'case.json')
        for name in ('case.json', 'bench.sv'):
            path = fixture / name
            require(path.is_file() and not path.is_symlink(), 'invalid fixture')
            shutil.copyfile(path, target / name)
        require(identity(target) == before, 'source changed')
        challenge = read(target / 'case.json')
        require(challenge['top'] == case['top'] and sources(challenge) == sources(case),
                'design mismatch')
        values, bits = measure(target)
        expected = challenge['expected']
        return dict(width=bits, outcomes=sha256(encoded(values)).hexdigest(),
                    checked=len(values), failures=sum(x != y for x,y in zip(values, expected, strict=True)))


def evaluate(trial, extra, pin):
    plan, repos, pre = registration(trial, trial.parent/'export/projects.json')
    require(pin == plan['stress'], 'stimulus not registered')
    rows = audit(trial, plan, repos, pre)
    submitted = {(r['case'], r['arm']):r for r in rows}
    fixtures = {i: {f:digest(extra / i / f) for f in ('bench.sv','case.json')} for i in ORDER}
    require(sha256(encoded({i + '/' + k:h for i,v in fixtures.items() for k,h in v.items()})).hexdigest() == pin, 'secondary fixture drift')
    result = {}
    closed = read(trial / 'closed.json')
    for i, order in ORDER.items():
        fixture = extra / i
        fixed = pre[i]['checks']['public_fixed']
        task = trial.parent / i
        require(all(fixtures[i]['bench.sv'] != digest(task / kind / 'bench.sv')
                    for kind in ('public','private')), 'duplicate test')
        original = task / 'public'
        controls_test = run_case(original, fixture)
        require(controls_test['failures'] > 0, 'no discriminating stimulus')
        with TemporaryDirectory() as tmp:
            correct = Path(tmp) / 'reference'
            shutil.copytree(original, correct)
            for name in sources(read(original / 'case.json')):
                shutil.copyfile(task / 'private' / 'rtl' / name, correct / name)
            require(identity(correct) == fixed['tree'], 'wrong reference tree')
            control = run_case(correct, fixture)
        require(control['failures'] == 0 and control['width'] == controls_test['width'],
                'invalid reference behavior')
        pair = read(trial / ('pair-' + i + '.json'))
        require(digest(trial / ('pair-' + i + '.json')) == closed[i], 'pair changed')
        cache, outcomes = {}, {}
        for a in order:
            rec = pair[a]
            old = submitted[i, a]
            if not (old['eligible'] and old['bound']):
                outcomes[a] = dict(status='NO_ELIGIBLE_PATCH', primary=old['passed'], passed=False)
                continue
            target = trial / (i + a) / 'public-check'
            tree = identity(target)
            require(tree == rec['candidate'], 'candidate drift')
            if tree not in cache:
                try:
                    cache[tree] = run_case(target, fixture)
                except (ValueError, OSError, subprocess.SubprocessError) as e:
                    cache[tree] = {'error': type(e).__name__}
            verdict = validation(cache[tree], control)
            outcomes[a] = dict(status='TESTED', primary=old['passed'], passed=verdict['passed'],
                               tree=tree, result=cache[tree], matches_reference=tree == fixed['tree'])
        result[i] = dict(controls=dict(original=controls_test, reference=control),
                         unique_submissions=len(cache), arms=outcomes)
    require(all(digest(extra/i/k)==h for i,v in fixtures.items() for k,h in v.items()),'stimulus drift')
    return dict(scope='SECONDARY_ONLY', trial_seal=PIN, additional_seal=pin, fixtures=fixtures,
                results=result, simulations=sum(2 + r['unique_submissions'] for r in result.values()),
                both={a:sum(r['arms'][a]['primary'] and r['arms'][a]['passed']
                            for r in result.values()) for a in 'ABG'})


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('trial', type=Path)
    p.add_argument('extra', type=Path)
    p.add_argument('pin')
    args = p.parse_args()
    print(json.dumps(evaluate(args.trial, args.extra, args.pin), indent=2, sort_keys=True))
