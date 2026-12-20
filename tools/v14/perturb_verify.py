"""Recheck paired denominators, public seals and simulator receipts without a rerun."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

from runtime.phase16 import digest, read
from tools.v13 import panel
from tools.v13.audit import validate_sim
from tools.v13.isolate import _public
from tools.v14 import perturb
from tools.v14.perturb_mechanism import evaluate, _static


def require(ok, message):
    if not ok:
        raise ValueError('perturbation audit: ' + message)


def _opaque(key):
    return sha256(key.encode()).hexdigest()[:24]


def _compare_rtl(base, new, width):
    """Independent inverse: remove only added ports, assignments and parity terms."""
    if not width:
        require(new == base, 'zero arm changed')
        return
    lines = new.splitlines()
    before, marker, names = lines[0].partition(',output wire ')
    require(marker and names.endswith(');'), 'additional observation ports')
    ports = names[:-2].split(',')
    require(len(set(ports)) == len(ports) == width, 'duplicate or absent probe')
    clk, _, req = before.split('input logic ')[1].split(',output logic ')[0].split(',')
    require(lines[-width-2:-2] == [f'assign {port} = {req} ^ {clk};' for port in ports],
            'new output depends on wait path')
    suffix = ',' + ','.join(ports) + '};'
    require(lines[-2].endswith(suffix), 'changed observation seed')
    old = [before + ');', *lines[1:-width-2], lines[-2][:-len(suffix)] + '};', lines[-1]]
    require('\n'.join(old)+'\n' == base, 'base RTL modified')


def verify_panel(root):
    require(read(root/'registration.json') == dict(
        protocol=digest(perturb.REGISTRY), generator=digest(Path(perturb.__file__)),
        base_generator=digest(Path(panel.__file__))), 'generator drift')
    public, labels = _public(root/'public'), read(root/'truth.json')
    record = read(root/'simulation.json')
    require(len(labels) == 192 and labels.keys() == public.keys() == record['stdout_sha256'].keys(),
            'scope')
    historical, packets, used = {}, {}, set()
    for family in panel.DESIGNS:
        for site in range(4):
            pair = f'{family}-{site}'
            for variant in ('plain', 'renamed'):
                old = _opaque(f'panel/{pair}/{variant}')
                rtl, fixed, tb, target, _, _ = panel.circuit(family, site, variant == 'renamed')
                reference = {}
                for count in (0, 8, 32):
                    key = _opaque(f'perturb/{pair}/{variant}/{count}')
                    used.add(key)
                    data = labels[key]
                    require((data['pair'], data['family'], data['variant'], data['target'], data['set']) ==
                            (pair, family, variant, target, f'fan{count}'), 'incorrect grouping')
                    validate_sim(root, key, data)
                    if count == 0:
                        historical[old] = {**data, 'set': 'panel'}
                        packets[old] = public[key]
                        base_manifest = read(root/'public'/key/'challenge.json')
                    manifest = read(root/'public'/key/'challenge.json')
                    for path, fingerprint in base_manifest['inputs'].items():
                        if path != 'source/unit.sv':
                            require(manifest['inputs'][path] == fingerprint, 'changed monitor or public metadata')
                    for arm, source in [('mutant', rtl), ('corrected', fixed)]:
                        out = root/'oracle'/key/arm
                        require((out/'bench.sv').read_text() == tb, 'stimulus')
                        _compare_rtl(source, (out/'design.sv').read_text(), count)
                        fingerprint = digest(out/'simulate.stdout')
                        require(fingerprint == record['stdout_sha256'][key][arm] ==
                                reference.setdefault(arm, fingerprint), 'simulation output changed')
    baseline = {name: sha256(json.dumps(d, separators=(',', ':')).encode()).hexdigest()
                for name, d in [('truth.json', historical), ('public/public.json', packets)]}
    require(baseline == record['baseline'] == read(perturb.ROOT/'configs/v1.3/cohorts.json')['panel'],
            'V1.3 freeze does not match')
    require(used == labels.keys() and record['runs'] == 384 and record['changed_stdout'] == 0,
            'denominator or run count')
    return dict(sites=32, paired_variants=2, arms=[0, 8, 32], samples=len(labels), runs=record['runs'],
                changed_stdout=0, original=baseline, public=digest(root/'public/public.json'),
                receipt=digest(root/'simulation.json'))


def verify_mechanism(root):
    results = evaluate(root)
    require(read(root/'results.json') == results, 'stale mechanism evaluation')
    labels = read(root/'truth.json')
    for key, label in labels.items():
        oracle = root/'oracle'/key
        public = root/'public'/key
        require(key == _opaque(f"queue/{label['kind']}/{label['variant']}"), 'unexpected test id')
        if 'target' in label:
            rtl, fixed, tb, target = _static(label['kind'], label['variant'])
            require(label['target'] == target and (public/'source/unit.sv').read_text() == rtl, 'site')
            for arm, src in [('mutant', rtl), ('corrected', fixed)]:
                out = oracle/arm
                require((out/'design.sv').read_text() == src and (out/'bench.sv').read_text() == tb
                        and digest(out/'simulate.stdout') == label['stdout'][arm], 'changed simulation arm')
                lines = (out/'simulate.stdout').read_text().splitlines()
                if arm == 'mutant':
                    require(lines[0] == 'ERROR: bench.sv:11: WAIT_EXPIRED' and 'Time: 430 ' in lines[1],
                            'timeout not reproduced')
                else:
                    require(lines[0] == 'EXIT', 'corrected output')
        else:
            trace = (oracle/'trace.vcd').read_bytes().split(b'$end', 1)
            require(len(trace) == 2 and b'$date synthetic $end' + trace[1] == (public/'trace.vcd').read_bytes()
                    and digest(oracle/'bench.sv') == label['stimulus']
                    and digest(oracle/'design.sv') == digest(public/'source/unit.sv')
                    and (oracle/'simulate.stdout').read_text().splitlines()[-1:] == ['OBSERVED'],
                    'trace drift')
    counts = {}
    for method in ('automatic', 'explicit'):
        rows = [r for r in results['rows'] if r['method'] == method]
        require(len(rows) == 24, 'mechanism checks missing')
        counts[method] = dict(static_coverage=sum(r['stream_hit'] is True for r in rows),
                              static_n=sum(r['stream_hit'] is not None for r in rows),
                              status=dict(Counter(r['status'] for r in rows)),
                              failed_checks=[r['case'] + '/' + r['variant'] for r in rows if not r['check']])
    return {k: v for k, v in results.items() if k != 'rows'} | dict(
        by_binding=counts, receipt=digest(root/'results.json'), replay_seal=read(root/'seal.json'))


def verify(perturb, mechanism):
    return dict(panel=verify_panel(Path(perturb)), mechanism=verify_mechanism(Path(mechanism)))


if __name__ == '__main__':
    print(json.dumps(verify(*sys.argv[1:]), indent=2))
