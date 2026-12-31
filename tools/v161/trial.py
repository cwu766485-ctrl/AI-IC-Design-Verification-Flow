"""Three-project, fixed-sequence evaluation. No search or extra public simulations."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
from types import SimpleNamespace
import runpy

from runtime import isolation as iso, model_adapter as adapter
from runtime.telemetry import Budget
from tools.v14.preflight import snapshot
from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import identity, SCHEMA
from tools.v14r6.observe import record
from tools.v15.focus import render
from tools.v15.trial_check import meter
from tools.v16.trial import TASK as BASE_TASK
from tools.v161.assist import evidence as brief
from tools.v161.repair import apply_answer, verified

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / 'docs/v1.6.1'
POLICY = read(DOC / 'protocol.json')
ORDER = dict(zip('124', POLICY['order'], strict=True))
TASK = BASE_TASK + '\nAn empty before string is allowed only at an actual blank original line.'
MODEL = 'gpt-6.2-sol'
EFFORT = 'medium'
BUDGET = Budget(500000, 50, 2, 600)
MAXIMUM = 9


def evidence(folder, trace, spec, arm):
    require(arm in 'BG' and len(arm) == 1, 'invalid arm')
    return render(folder, trace, spec) if arm == 'B' else brief(folder, trace, spec)


def coordinator(base):
    # Give the unchanged session runner private module globals. Never mutate V1.6.
    original = runpy.run_module('tools.v16.trial')
    ctx = original['run_arm'].__globals__
    ctx.update(BASE=base, RUN=base / 'trial', ROOT=ROOT, CLI=adapter.discover_codex(),
               BUDGET=BUDGET, MODEL=MODEL, EFFORT=EFFORT, TASK=TASK, evidence=evidence,
               apply_answer=apply_answer)
    return SimpleNamespace(**ctx)


def registration(c):
    pin = (c.BASE / 'source.pin').read_text().strip()
    require(Path.cwd() == ROOT and sp.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() == pin
            and not sp.check_output(['git', 'status', '--porcelain']), 'unfrozen coordinator')
    require(ORDER == {'1': 'ABG', '2': 'BGA', '4': 'GAB'}
            and POLICY['limits']['max_arms'] == MAXIMUM, 'scope')
    projects = read(c.BASE / 'export/projects.json')
    controls = read(DOC / 'precheck.json')
    for i in ORDER:
        require(projects[i]['repo'] + '@' + projects[i]['fix'] == POLICY['sources'][int(i)-1]
                and digest(c.BASE / i / 'precheck.json') == controls[i]['precheck_sha256'],
                'project or precheck drift')
    return dict(version='aicflow-v161-1', source=pin, coordinator=digest(Path(__file__)),
                runner=digest(ROOT / 'tools/v16/trial.py'), inputs={i:c.taskmap(i) for i in ORDER},
                order=ORDER, model=MODEL, effort=EFFORT, CLI=adapter.codex_version(c.CLI),
                cli_sha=digest(c.CLI), toolchain=snapshot(), common_prompt_sha=sha256(TASK.encode()).hexdigest(),
                schema=SCHEMA, maximum=MAXIMUM, per_arm=vars(BUDGET), policy=POLICY,
                projects=digest(c.BASE / 'export/projects.json'))


def freeze(c):
    c.RUN.mkdir(mode=0o700)
    save(c.RUN / 'plan.json', registration(c))
    save(c.RUN / 'answer-schema.json', SCHEMA)
    for i in ORDER:
        task = c.BASE / i
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / 'work'
            c.setup(work, task)
            home = Path(tmp) / 'home'
            cx = home / '.codex'
            cx.mkdir(parents=True)
            (cx / 'config.toml').write_text(iso.config_text(c.CLI, work))
            test = c.probe(work, cx, iso.clean_environment(home, cx), task)
        pre = read(task / 'precheck.json')
        require(pre['original_equal'] and pre['mismatches'] > 0, 'trace precheck')
        pre['contexts'] = {}
        trace = record(task / 'public')
        for arm in 'BG':
            body, info = evidence(task / 'public', trace, (task / 'spec.md').read_text(), arm)
            item = dict(brief_sha=sha256(body.encode()).hexdigest(),
                        selection_sha=sha256(encoded(info)).hexdigest(), size=len(body.encode()))
            if arm == 'B':
                require(all(item[k] == pre[k] for k in ('brief_sha','selection_sha')), 'V1.5 drift')
            pre['contexts'][arm] = item
        save(c.RUN / ('preflight-' + i + '.json'), dict(isolation=test, **pre))
    save(c.RUN / 'seal.json', {p.name:digest(p) for p in c.RUN.iterdir()})
    print('frozen', digest(c.RUN / 'seal.json'), flush=True)


def verify(c, pin):
    require(digest(c.RUN / 'seal.json') == pin, 'registration mismatch')
    for f, h in read(c.RUN / 'seal.json').items():
        require(digest(c.RUN / f) == h, 'changed plan')
    require(registration(c) == read(c.RUN / 'plan.json'), 'preflight drift')


def assess(c, i, arms):
    require(all(x['public_inputs'] == arms['A']['public_inputs'] for x in arms.values()), 'different inputs')
    task = c.BASE / i
    pre = read(task / 'precheck.json')
    for arm, rec in arms.items():
        if rec['bound'] and rec['eligible']:
            base = c.RUN / (i + arm)
            target = base / 'extra'
            shutil.copytree(base / 'public-check', target)
            for f in ('case.json', 'bench.sv'):
                shutil.copyfile(task / 'private' / f, target / f)
            require(identity(target) == rec['candidate'], 'changed candidate')
            rec['extra'] = c.test_design(target)
            rec['matches_reference'] = rec['candidate'] == pre['checks']['public_fixed']['tree']
        rec['tests_pass'] = verified(rec, pre)
    save(c.RUN / ('pair-' + i + '.json'), arms)
    print(i, 'verified', {a:r['tests_pass'] for a,r in arms.items()}, flush=True)


def run(c, pin):
    verify(c, pin)
    require(not (c.RUN / 'closed.json').exists(), 'closed')
    with (c.RUN / 'started.json').open('x') as first:
        first.write(encoded(dict(seal=pin, max_attempts=MAXIMUM)).decode())
    seen = set()
    for i, order in ORDER.items():
        arms = {}
        for arm in order:
            verify(c, pin)
            require(len(list(c.RUN.glob('*/private/attempt.json'))) == len(seen) < MAXIMUM, 'attempt count')
            rec = c.run_arm(i, arm)
            meter(c.RUN / (i + arm) / 'private/events.jsonl', rec, seen)
            arms[arm] = rec
        assess(c, i, arms)
    verify(c, pin)
    require(len(seen) == MAXIMUM, 'incomplete')
    save(c.RUN / 'closed.json', {k:digest(c.RUN / ('pair-' + k + '.json')) for k in ORDER})
    print('closed', len(seen), flush=True)


if __name__ == '__main__':
    c = coordinator(Path(os.environ['AIC_V161_EVALUATOR']).resolve())
    if sys.argv[1:] == ['freeze']:
        freeze(c)
    elif len(sys.argv) == 3 and sys.argv[1] == 'verify':
        verify(c, sys.argv[2])
    elif len(sys.argv) == 4 and sys.argv[1] == 'run' and sys.argv[3] == 'authorized-3-three-arm':
        run(c, sys.argv[2])
    else:
        raise SystemExit('expected preflight freeze, verify or explicitly approved execution')
