"""Evaluator-only paired intervention on the seen V1.3 panel.

Nothing in this module is mounted for ranking. All cohorts share the same
32 underlying sites. Every intervention includes both naming presentations.
"""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from runtime.phase16 import digest, read
from tools.v12.offline import write
from tools.v12.transfer.packets import seal
from tools.v12.transfer.simulate import run_sv
from tools.v13 import panel
from tools.v13.audit import validate_sim

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / 'configs/v1.4/perturb.json'
FAILURE = 'UVM_ERROR monitor.sv(11) @ 430 ns: env [TIMEOUT] WAIT_EXPIRED'


def _hash(text):
    return sha256(text.encode()).hexdigest()


def add_outputs(rtl, width, *, anonymous):
    """Add a nested set of independent taps to the public telemetry reduction.

    Equal pairs cancel on the panel's two-state clock and request. The checker
    never waits on telemetry. This is not a four-state equivalence claim.
    """
    if width not in (0, 8, 32):
        raise ValueError('unregistered additional output count')
    if width == 0:
        return rtl
    lines = rtl.splitlines()
    header = re.fullmatch(
        r'module (\w+)\(input logic (\w+),\w+,(\w+),output logic \w+,(\w+)\);',
        lines[0])
    if not header:
        raise ValueError('unexpected panel header')
    top, clk, req, seed = header.groups()
    if (lines[-1] != 'endmodule' or not re.fullmatch(
            rf'assign {seed} = \^\{{[\w,]+\}};', lines[-2])):
        raise ValueError('unexpected telemetry reduction')
    taps = [f'extra_probe{i}' for i in range(width)]
    if anonymous:
        taps = ['q' + _hash(f'{top}/{name}')[:12] for name in taps]
    if len(set(taps)) != width or set(taps).intersection(panel.IDENT.findall(rtl)):
        raise ValueError('output name collision')
    names = ','.join(taps)
    lines[0] = lines[0][:-2] + ',output wire ' + names + ');'
    lines[-2] = lines[-2][:-2] + ',' + names + '};'
    lines[-2:-2] = [f'assign {name} = {req} ^ {clk};' for name in taps]
    return '\n'.join(lines) + '\n'


def _simulate(root, key, rtl, fixed, tb):
    oracle = root/'oracle'/key
    receipts = {}
    for arm, design in [('mutant', rtl), ('corrected', fixed)]:
        sim = run_sv(design, tb, oracle/arm)
        if not sim['ok']:
            raise ValueError((key, arm, sim))
        receipts[arm] = _hash(sim['stdout'])
    return dict(version=sim['version'], corrected=digest(oracle/'corrected/design.sv'),
                stimulus=digest(oracle/'mutant/bench.sv')), receipts


def generate(root: Path):
    spec = read(REGISTRY)['panel']
    if (len(panel.DESIGNS), spec['families'], spec['sites_per_family'],
            spec['variants'], spec['additional_outputs']) != (8, 8, 4, ['plain', 'renamed'], [0, 8, 32]):
        raise ValueError('intervention scope changed')
    root.mkdir(mode=0o700)
    write(root/'registration.json', {'protocol': digest(REGISTRY), 'generator': digest(Path(__file__)),
                                     'base_generator': digest(Path(panel.__file__))})
    truth, public, original, baseline, receipts = {}, {}, {}, {}, {}
    for family in panel.DESIGNS:
        for site in range(4):
            pair = f'{family}-{site}'
            for variant in spec['variants']:
                anon = variant == 'renamed'
                rtl, fixed, tb, target, top, seed = panel.circuit(family, site, anon)
                old = _hash(f'panel/{pair}/{variant}')[:24]
                for count in spec['additional_outputs']:
                    key = _hash(f'perturb/{pair}/{variant}/{count}')[:24]
                    mutant, corrected = [add_outputs(src, count, anonymous=anon) for src in (rtl, fixed)]
                    meta, logs = _simulate(root, key, mutant, corrected, tb)
                    label = dict(pair=pair, family=family, variant=variant, target=target,
                                 set=f'fan{count}', **meta)
                    seal(root/'public'/key, mutant, top, seed, FAILURE, checker=tb)
                    validate_sim(root, key, label)
                    truth[key] = label
                    public[key] = digest(root/'public'/key/'challenge.json')
                    receipts[key] = logs
                    if count == 0:
                        original[old] = {**label, 'set': 'panel'}
                        baseline[old] = public[key]
                        reference = logs
                    if logs != reference or meta['stimulus'] != original[old]['stimulus']:
                        raise ValueError(('intervention changed observable outcome', key))
    # Check BOTH original manifests, including their order, after inverting the
    # synthetic id namespace. A missing pair or a changed V1.3 fixture fails.
    seals = {path: _hash(json.dumps(data, separators=(',', ':')))
             for path, data in [('truth.json', original), ('public/public.json', baseline)]}
    if seals != read(ROOT/'configs/v1.3/cohorts.json')['panel'] or len(truth) != 192:
        raise ValueError(('baseline misalignment', seals))
    write(root/'truth.json', truth)
    write(root/'public/public.json', public)
    write(root/'simulation.json', dict(baseline=seals, runs=len(truth)*2, stdout_sha256=receipts,
                                       changed_stdout=0, version=meta['version']))


if __name__ == '__main__':
    generate(Path(sys.argv[1]))
