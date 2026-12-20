"""Evaluator-side provenance, disjointness and differential checks for V1.4."""
from collections import Counter
from hashlib import sha256
from itertools import combinations
from pathlib import Path
import json
import re
import sys

from pyslang import ast, syntax

from runtime.phase16 import digest, read
from tools.v13.audit import validate_sim
from tools.v13.isolate import _public
from tools.v14.corpus import audit, circuit, CHOICE, CORES, FAILURE, HEADER, PLAN


def _require(valid, msg):
    if not valid:
        raise ValueError(msg)


def semantic_shape(core):
    """Discard symbol spelling, location and literal payload after elaboration."""
    compiler = ast.Compilation()
    compiler.addSyntaxTree(syntax.SyntaxTree.fromText(
        HEADER + '\nwire finished;\n' + core + '\nendmodule'))
    nodes = []

    def visit(node):
        nodes.append((node.kind.name, str(getattr(node, 'op', ''))))

    compiler.getRoot().visit(visit)
    _require(not any(d.isError() for d in compiler.getAllDiagnostics()), 'core elaboration failed')
    width = PLAN['grouping']['syntax_shingle']
    return {tuple(nodes[i:i + width]) for i in range(len(nodes) - width + 1)}


def source_groups():
    """Core-only audit. The checker, telemetry and timing harness are shared."""
    registered = audit()
    profiles = {name: semantic_shape(CHOICE.sub(r'\1', core)) for name, core in CORES.items()}
    peak = 0
    for a, b in combinations(profiles.values(), 2):
        peak = max(peak, len(a & b) / len(a | b))
    _require(peak < PLAN['grouping']['jaccard_min'], 'group related templates before splitting')
    return {'cores': len(profiles), 'comparisons': len(registered['comparisons']),
            'max_syntax': max(row['jaccard'] for row in registered['comparisons']),
            'max_elaborated': peak, 'threshold': PLAN['grouping']['jaccard_min']}


def schedule(split):
    if split not in PLAN['order']:
        raise ValueError('unregistered split')
    expected = {}
    for family in PLAN['order'][split]:
        for site in PLAN['sites']:
            for variant in PLAN['variants']:
                text = f"{PLAN['seed']}/packet/{family}/{site}/{variant}"
                n = sha256(text.encode()).hexdigest()[:24]
                _require(n not in expected, 'id collision')
                expected[n] = (family, site, variant)
    return expected


def _check_case(root, n, spec, label, split):
    family, site, variant = spec
    rtl, corrected, tb, target, top, seed = circuit(family, site, variant == 'renamed')
    expected = dict(family=family, split=split, variant=variant, pair=f'{family}-{site}',
                    set='pilot', domain=PLAN['domains'][family], target=target,
                    protocol=PLAN['checker_schedule'][site % 2])
    _require(all(label.get(k) == v for k, v in expected.items()), 'unregistered provenance or target')
    validate_sim(root, n, label)
    packet = root/'public'/n
    _require((packet/'source/unit.sv').read_text() == rtl and
             (packet/'source/monitor.sv').read_text() == tb and
             (packet/'failure.log').read_text() == FAILURE + '\n' and
             (root/'oracle'/n/'corrected/design.sv').read_text() == corrected, 'source drift')
    cfg = read(packet/'config.json')
    _require(cfg == {'compile': {'argv': ['vcs', 'unit.sv'], 'top': top, 'rtl_files': ['unit.sv']},
                     'signals': [top + '.' + seed], 'ranking_mode': 'R11', 'evidence_mode': 'E5'},
             'unexpected public features')
    wave = root/'wave_runs'/n
    _require((wave/'design.sv').read_text() == '`timescale 1ns/1ns\n' + rtl, 'non-public wave source')
    trace = re.sub(rb'\A\$date\s+.*?\$end', b'$date synthetic $end',
                   (wave/'wave.vcd').read_bytes(), count=1, flags=re.S)
    _require((root/'waves'/f'{n}.vcd').read_bytes() == trace, 'wave replay drift')
    lines = (wave/'simulate.stdout').read_text().splitlines()
    _require([line for line in lines if line.startswith('OBS ')] ==
             [f'OBS {t} 1' for t in range(35, 430, 10)] and
             'ERROR: bench.sv:12: WAIT_EXPIRED' in lines and any('Time: 430 ' in line for line in lines),
             'missing, unknown or inconsistent observation')


def verify(root, split):
    """Verify complete source ownership without trusting a row's split string."""
    root = Path(root)
    expected = schedule(split)
    meta = read(root/'manifest.json')
    _require(meta == dict(audit(), split=split, ids=list(expected)), 'registration changed')
    labels = read(root/'truth.json')
    receipts = read(root/'receipts.json')
    waves = read(root/'waves/waves.json')
    _public(root/'public')
    public = read(root/'public/public.json')
    for table in (labels, receipts, waves, public):
        _require(list(table) == list(expected), 'sample scope or order changed')
    _require({p.name for p in (root/'waves').iterdir()} == {'waves.json', *(n+'.vcd' for n in expected)},
             'unexpected wave file')
    outcomes, counts = {}, Counter()
    for n, spec in expected.items():
        label = labels[n]
        _check_case(root, n, spec, label, split)
        _require(digest(root/'waves'/f'{n}.vcd') == waves[n], 'wave checksum')
        _require(receipts[n]['valid'] and receipts[n]['wave'], 'failed differential')
        symptom = []
        for arm in ('mutant', 'corrected'):
            log = (root/'oracle'/n/arm/'simulate.stdout').read_text()
            _require(receipts[n][arm] == dict(ok=True, stdout=log, error=''), 'output mismatch')
            symptom.append(log)
        _require(outcomes.setdefault(label['pair'], symptom) == symptom, 'renaming changed response')
        counts[label['protocol']] += 1
    return {'split': split, 'families': len(PLAN['order'][split]), 'pairs': len(outcomes),
            'packets': len(labels), 'differential_runs': len(labels)*2, 'wave_replays': len(waves),
            'protocols': dict(counts), 'manifest_sha256': digest(root/'manifest.json'),
            'public_sha256': digest(root/'public/public.json'), 'waves_sha256': digest(root/'waves/waves.json'),
            'truth_sha256': digest(root/'truth.json'), 'receipts_sha256': digest(root/'receipts.json')}


if __name__ == '__main__':
    print(json.dumps({'audit': source_groups(), **verify(Path(sys.argv[1]), sys.argv[2])}, indent=2))
