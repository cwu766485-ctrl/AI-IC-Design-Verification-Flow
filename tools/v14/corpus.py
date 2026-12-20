"""Offline evaluator for the V1.4 synthetic pilot. Never import in a predictor."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import re
import sys

from pyslang import syntax

from runtime.phase16 import digest
from tools.v12.offline import write
from tools.v12.transfer.packets import seal
from tools.v12.transfer.simulate import run_sv
from tools.v13.challenge import fixture
from tools.v14.corpus_templates import CORES

CONFIG = Path(__file__).resolve().parents[2] / 'configs/v1.4/corpus.json'
PLAN = json.loads(CONFIG.read_text())
CHOICE = re.compile(r'«([^¦»\n]+)¦([^«¦»\n]+)»')
HEADER = 'module engine(input logic clock,reset,start,output logic pending,telemetry);'
FAILURE = 'UVM_ERROR monitor.sv(11) @ 430 ns: env [TIMEOUT] WAIT_EXPIRED'


def _sha(text):
    return sha256(text.encode()).hexdigest()


def _parse(text):
    tree = syntax.SyntaxTree.fromText(text)
    if len(tree.diagnostics):
        raise ValueError('syntax error in synthetic input')
    return tree


def _identifiers(text):
    tokens = []

    def visit(node):
        if node.kind.name == 'Identifier' and node.rawText != 'tb':
            tokens.append((node.location.offset, node.rawText))

    _parse(text).root.visit(visit)
    return tokens


def _rename(text, names):
    # Generated sources are ASCII after rendering. Pyslang locations are bytes.
    for offset, old in reversed(_identifiers(text)):
        text = text[:offset] + names[old] + text[offset + len(old):]
    return text


def shape(core):
    """Identifier- and literal-independent ordered syntax for a core alone."""
    tokens = []
    _parse(HEADER + '\n' + core + '\nendmodule').root.visit(lambda x: tokens.append(x.kind.name))
    n = PLAN['grouping']['syntax_shingle']
    return {tuple(tokens[i:i+n]) for i in range(len(tokens)-n+1)}


def audit():
    """Check lineage and normalized reference cores before any prediction."""
    families = [f for names in PLAN['order'].values() for f in names]
    if len(set(families)) != len(families) or set(families) != set(CORES) or set(families) != set(PLAN['domains']):
        raise ValueError('missing or repeated lineage')
    signatures = {f: shape(CHOICE.sub(r'\1', CORES[f])) for f in families}
    comparisons = []
    for left, right in combinations(families, 2):
        a, b = signatures[left], signatures[right]
        jaccard = len(a & b) / len(a | b)
        if jaccard >= PLAN['grouping']['jaccard_min']:
            raise ValueError(f'near-duplicate cores require grouping before use: {left}, {right}')
        comparisons.append({'cores': [left, right], 'jaccard': jaccard})
    return {'protocol': digest(CONFIG), 'generator': digest(Path(__file__)),
            'templates': digest(Path(__file__).with_name('corpus_templates.py')),
            'families': PLAN['order'], 'comparisons': comparisons}


def circuit(family, site, anon):
    """One source mutation. Never pass the family, site or correction into scoring."""
    core = CORES[family].strip().splitlines()
    positions = [i for i, line in enumerate(core) if CHOICE.search(line)]
    if len(positions) != len(PLAN['sites']) or len(CHOICE.findall(CORES[family])) != len(positions):
        raise ValueError('expected one mutation per site')
    lines = [HEADER, 'wire finished;', *core, 'reg launched;',
             'always @(posedge clock) launched <= start;', 'assign pending = launched || !finished;']
    loads = PLAN['telemetry_loads']
    taps = ['observe' + str(i) for i in range(loads[site % len(loads)])]
    lines.extend('wire ' + tap + ' = clock ^ start;' for tap in taps)
    lines.extend(['assign telemetry = ^{' + ','.join(taps) + '};', 'endmodule'])
    row = positions[site] + 2
    fixed = [CHOICE.sub(r'\1', line) for line in lines]
    mutated = fixed.copy()
    mutated[row] = CHOICE.sub(r'\2', lines[row])
    if fixed[row] == mutated[row]:
        raise ValueError('empty mutation')
    rtl, corrected = ('\n'.join(body) + '\n' for body in (mutated, fixed))
    protocol = PLAN['checker_schedule'][site % 2]
    tb = fixture('prefix', int(protocol == 'loop'), False)[2]
    aliases = {}
    if anon:
        names = {name for text in (rtl, corrected, tb) for _, name in _identifiers(text)}
        aliases = {n: 'v' + _sha(f"{PLAN['seed']}/{family}/{site}/{n}")[:16] for n in names}
        if len(set(aliases.values())) != len(names):
            raise ValueError('alias collision')
        rtl, corrected, tb = (_rename(text, aliases) for text in (rtl, corrected, tb))
    return rtl, corrected, tb, row+1, aliases.get('engine', 'engine'), aliases.get('telemetry', 'telemetry')


def _wave(packet, directory, output):
    """Only read sealed buggy inputs. Add a passive dump and edge monitor."""
    rtl = (packet/'source/unit.sv').read_text()
    tb = (packet/'source/monitor.sv').read_text()
    clock = re.search(r'always #5 (\w+)=', tb)[1]
    busy = re.search(r"if\((\w+)!==1'b1\)", tb)[1]
    extra = ('initial begin $dumpfile("wave.vcd"); $dumpvars(0,tb); end\n'
             f'always @(posedge {clock}) if ($time >= 35) $display("OBS %0t %b",$time,{busy});\n')
    timescale = '`timescale 1ns/1ns\n'
    bench = timescale + tb.replace('endmodule', extra + 'endmodule')
    sim = run_sv(timescale + rtl, bench, directory)
    lines = sim['stdout'].splitlines()
    obs = [line for line in lines if line.startswith('OBS ')]
    if (not sim['ok'] or obs != [f'OBS {t} 1' for t in range(35, 430, 10)]
            or 'ERROR: bench.sv:12: WAIT_EXPIRED' not in lines or 'Time: 430 ' not in sim['stdout']):
        return False
    # Drop wall-clock metadata only. Preserve every transition.
    data = re.sub(rb'\A\$date\s+.*?\$end', b'$date synthetic $end', (directory/'wave.vcd').read_bytes(),
                  count=1, flags=re.S)
    with output.open('xb') as stream:
        stream.write(data)
    return True


def _make(job):
    root, split, n, family, site, variant = job
    rtl, corrected, tb, target, top, seed = circuit(family, site, variant == 'renamed')
    oracle = root/'oracle'/n
    result = {'split': split, 'pair': f'{family}-{site}', 'family': family, 'variant': variant,
              'target': target, 'set': 'pilot', 'domain': PLAN['domains'][family],
              'protocol': PLAN['checker_schedule'][site % 2]}
    receipt = {}
    for arm, source in [('mutant', rtl), ('corrected', corrected)]:
        sim = run_sv(source, tb, oracle/arm)
        lines = [line for line in sim['stdout'].splitlines() if '$finish called at' not in line]
        valid = (lines == ['EXIT'] if arm == 'corrected' else
                 len(lines) == 2 and lines[0] == 'ERROR: bench.sv:11: WAIT_EXPIRED' and 'Time: 430 ' in lines[1])
        receipt[arm] = {'ok': bool(sim['ok'] and valid), 'error': sim['error'], 'stdout': sim['stdout']}
        result['version'] = sim['version']
    ok = all(r['ok'] for r in receipt.values())
    if ok:
        result.update(corrected=digest(oracle/'corrected/design.sv'), stimulus=digest(oracle/'mutant/bench.sv'))
        packet = root/'public'/n
        seal(packet, rtl, top, seed, FAILURE, checker=tb)
        receipt['wave'] = _wave(packet, root/'wave_runs'/n, root/'waves'/f'{n}.vcd')
    receipt['valid'] = bool(ok and receipt['wave'])
    return n, result, receipt


def generate(root, split):
    """Create one private split directory, refusing reuse or partial success."""
    root = Path(root)
    manifest = audit()
    jobs = []
    for family in PLAN['order'][split]:
        for site in PLAN['sites']:
            for variant in PLAN['variants']:
                n = _sha(f"{PLAN['seed']}/packet/{family}/{site}/{variant}")[:24]
                jobs.append((root, split, n, family, site, variant))
    root.mkdir(mode=0o700, parents=True)
    (root/'waves').mkdir(mode=0o700)
    manifest.update(split=split, ids=[job[2] for job in jobs])
    write(root/'manifest.json', manifest)
    truth, receipts = {}, {}
    with ThreadPoolExecutor(4) as pool:
        for n, result, receipt in pool.map(_make, jobs):
            truth[n] = result
            receipts[n] = receipt
    write(root/'truth.json', truth)
    write(root/'receipts.json', receipts)
    if len(truth) != len(jobs) or not all(r['valid'] for r in receipts.values()):
        raise ValueError(f'{split}: incomplete differential, keep all scheduled cases and inspect receipts')
    write(root/'public/public.json', {n: digest(root/'public'/n/'challenge.json') for n in truth})
    write(root/'waves/waves.json', {n: digest(root/'waves'/f'{n}.vcd') for n in truth})
    return manifest


if __name__ == '__main__':
    generate(Path(sys.argv[1]), sys.argv[2])
