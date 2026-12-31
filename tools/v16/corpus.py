"""Generate a fixed, differential, paired synthetic next-observation benchmark.

Only the public dictionary is input to feature extraction. The manifest is an
index for the coordinator, and oracle is restricted to offline scoring. No model
predictions, real-project paths, or histories enter generation or filtering.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile

from tools.v16.corpus_designs import DESIGNS

SPLIT = Path(__file__).resolve().parents[2] / 'docs/v1.6/corpus_split.json'
SPLIT_SHA = 'd94c86d482170f1842751ed8d28b51e60d5550e12f74674cd2727424861d2418'
SEED = 0xC016AD
CYCLES = 128
PER_FAMILY = 34
CANDIDATES = 112
PINS = ('data_a', 'data_b', 'ctl', 'aux')
IDENT = re.compile(r'(?<!\x27)\b[a-z_]\w*')
OP = re.compile(r'&&|\|\||<<|>>|<=|>=|==|!=|[+*^&|<>-]')
OP_SUB = {'&&': '||', '||': '&&', '<<': '>>', '>>': '<<', '<': '>', '>': '<',
          '<=': '>=', '>=': '<=', '==': '!=', '!=': '==', '+': '-', '-': '+',
          '*': '+', '^': '|', '|': '&', '&': '^'}


def check(valid, msg):
    if not valid:
        raise ValueError(msg)


def digest(data):
    return sha256(data).hexdigest()


def save(path, obj):
    data = (json.dumps(obj, separators=(',', ':'), ensure_ascii=True) + '\n').encode()
    with path.open('xb') as stream:
        stream.write(data)
    return digest(data)


def partitions():
    raw = SPLIT.read_bytes()
    check(digest(raw) == SPLIT_SHA, 'split fingerprint changed')
    parts = json.loads(raw)
    names = sum(parts.values(), [])
    check(len(names) == len(set(names)) == 30 and set(names) == set(DESIGNS), 'bad partition')
    return parts


def rng(name, role):
    return random.Random(digest(f'{SEED}/{name}/{role}'.encode()))


def equations(family):
    return [tuple(line.split(' ', 2)) for line in DESIGNS[family].strip().splitlines()]


def aliases(family, rows):
    # Apply one bijection to every connection, including clock, reset and ports.
    names = ['tick', 'clear', *PINS] + [target for target, _, _ in rows]
    ids = [f'n{x:03d}' for x in range(len(names))]
    rng(family, 'rename').shuffle(ids)
    return dict(zip(names, ids, strict=True))


def rename(text, mapping):
    return IDENT.sub(lambda match: mapping.get(match[0], match[0]), text)


def emit(rows):
    """Fixed scaffolding. Each equation maps to one distinct source line."""
    lines = ['module core(input tick, clear, input [7:0] data_a, data_b, ctl, aux, '
             'output [7:0] response);']
    for target, kind, _ in rows:
        if target != 'response':
            decl = 'reg' if kind == '<-' else 'wire'
            lines.append(f'{decl} [7:0] {target};')
    for target, kind, rhs in rows:
        check(kind in ('=', '<-'), 'bad assignment')
        if kind == '<-':
            lines.append(f'always @(posedge tick) if (clear) {target} <= 0; else {target} <= {rhs};')
        else:
            lines.append(f'assign {target} = {rhs};')
    return '\n'.join(lines + ['endmodule', ''])


def mutations(family, rows):
    """Single-operator edits and single-source reroutes with no combinational loops.

    Interleave mutable statements and give each operand its first edit before
    trying replacement alternatives for that operand. Keep the first 112 edits.
    """
    r = rng(family, 'mutate')
    available = [*PINS, *(t for t, k, _ in rows if k == '<-')]
    groups = []
    for i, (target, kind, rhs) in enumerate(rows):
        queue = []
        for m in OP.finditer(rhs):
            queue.append([('operator', m, OP_SUB[m[0]])])
        for m in IDENT.finditer(rhs):
            check(m[0] in available, 'unbound operand ' + m[0])
            choices = [v for v in available if v != m[0]]
            r.shuffle(choices)
            queue.append([('operand', m, choice) for choice in choices])
        ordered = []
        while queue:
            r.shuffle(queue)
            for q in queue:
                edit, m, replacement = q.pop(0)
                changed = rhs[:m.start()] + replacement + rhs[m.end():]
                mutant = rows[:i] + [(target, kind, changed)] + rows[i+1:]
                ordered.append((mutant, dict(target=target, line=len(rows)+i+1,
                                             column=m.start(), edit=edit, old=m[0], new=replacement)))
            queue = [q for q in queue if q]
        groups.append(ordered)
        if kind == '=':
            available.append(target)
    selected = []
    while groups and len(selected) < CANDIDATES:
        r.shuffle(groups)
        selected.extend(g.pop(0) for g in groups if g)
        groups = [g for g in groups if g]
    return selected[:CANDIDATES]


def stimulus(family):
    source = rng(family, 'drive')
    # Quiescent prefix, boundary values, then identical unbiased bytes per pair.
    return [(0, 0, 0, 0)] * 4 + [(1, 255, 255, 1), (255, 1, 0, 255)] + [
        tuple(source.randrange(256) for _ in PINS) for _ in range(CYCLES-6)]


def simulate(rows, variants, vectors, mapping):
    """Run all isolated instances together. The harness never drives a DUT probe.

    Named and anonymous batches are compiled and executed separately. Observation
    i is settled before the edge accepting inputs i, after the previous edge.
    """
    units, harness, samples = [], [
        'module batch;', 'reg tick, clear;', 'reg [7:0] data_a, data_b, ctl, aux;',
        f'reg [31:0] stimulus [0:{len(vectors)-1}];', 'integer i;'], []
    for j, source in enumerate(variants):
        units.append(rename(source, mapping).replace('module core(', f'module unit{j}(', 1))
        harness.append(f'unit{j} u{j}(tick, clear, data_a, data_b, ctl, aux, );')
        probes = ','.join('u'+str(j)+'.'+mapping.get(t, t) for t, _, _ in rows)
        samples.append('$display("%h", {' + probes + '});')
    harness += ['initial begin', '$readmemh("vectors.hex", stimulus);',
                'tick=0; clear=1; data_a=0; data_b=0; ctl=0; aux=0;',
                '#1; tick=1; #1; tick=0; clear=0;',
                f'for (i=0; i<{len(vectors)}; i=i+1) begin',
                '{data_a,data_b,ctl,aux}=stimulus[i]; #1;', *samples,
                'tick=1; #1; tick=0; end', 'end', 'endmodule']
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder/'batch.sv').write_text('\n'.join(units+harness)+'\n')
        (folder/'vectors.hex').write_text(''.join(bytes(v).hex()+'\n' for v in vectors))
        subprocess.run(['iverilog', '-g2012', '-s', 'batch', '-o', 'batch', 'batch.sv'],
                       cwd=tmp, check=True, timeout=60)
        stdout = subprocess.check_output(['vvp', '-n', 'batch'], cwd=tmp, timeout=60)
    raw = stdout.splitlines()
    check(len(raw) == len(vectors)*len(variants), 'bad checkpoint count')
    # fromhex also rejects any unobserved, X or high-impedance bit.
    packed = [bytes.fromhex(row.decode()) for row in raw]
    check(all(len(data) == len(rows) for data in packed), 'incomplete samples')
    return [packed[j::len(variants)] for j in range(len(variants))]


def dependencies(rows, mapping):
    """Index the generated grammar only. Outer select conditions are static hints."""
    edges = []
    for i, (target, _, rhs) in enumerate(rows):
        guard, question, _ = rhs.partition('?')
        conditions = set(IDENT.findall(guard)) if question else set()
        line = len(rows)+i+1
        for name in dict.fromkeys(IDENT.findall(rhs)):
            edges.append(dict(signal=mapping.get(name, name), target=mapping.get(target, target),
                              span=['dut.sv', line, line], priority=[0, 0, int(name in conditions)]))
    return edges


def public(rows, mapping, vectors, expected, packed):
    taps = [mapping.get(t, t) for t, _, _ in rows]
    pins = [mapping.get(n, n) for n in PINS]
    case = dict(files=['dut.sv'], top='core', outputs=[taps[-1]], observe=taps[-1], expected=expected)
    trace = dict(width=8, values=[p[-1] for p in packed],
                 pins=[dict(zip(pins, v, strict=True)) for v in vectors],
                 probes=[dict(zip(taps, p, strict=True)) for p in packed],
                 dependencies=dependencies(rows, mapping))
    return dict(case=case, trace=trace, rtl=rename(emit(rows), mapping))


def family_batch(args):
    family, out = args
    rows = equations(family)
    edits = mutations(family, rows)
    vectors = stimulus(family)
    mapping = aliases(family, rows)
    sources = [emit(rows)] + [emit(mutant) for mutant, _ in edits]
    check(len(set(sources)) == len(sources), 'duplicate edit')
    named = simulate(rows, sources, vectors, {})
    anon = simulate(rows, sources, vectors, mapping)
    check(named == anon, 'renaming changed sampled values')
    golden = named[0]
    expected = [p[-1] for p in golden]
    samples, log, seen = [], [], set()
    for index, (mutant, info) in enumerate(edits, 1):
        line = info['line']
        diff = [i for i, (a, b) in enumerate(zip(sources[0].splitlines(), sources[index].splitlines(),
                                                strict=True), 1) if a != b]
        check(diff == [line], 'not one source site')
        actual = named[index]
        values = bytes(p[-1] for p in actual)
        key = digest(values)
        first = next((i for i, v in enumerate(values) if v != expected[i]), None)
        if first is None:
            status = 'no_mismatch'
        elif key in seen:
            status = 'duplicate_response'
        elif len(samples)//2 >= PER_FAMILY:
            status = 'above_quota'
        else:
            status = 'accepted'
        pair = digest((family + '/' + sources[index]).encode())[:24]
        log.append(dict(index=index, pair=pair, status=status, first=first, response_sha=key,
                        rtl_sha=digest(sources[index].encode()), **info))
        seen.add(key)
        if status != 'accepted':
            continue
        column = line - len(rows) - 1
        changed = [i for i, p in enumerate(actual) if p[column] != golden[i][column]]
        check(changed and changed[0] <= first, 'no causal precursor')
        for variant, names, readings in (('named', {}, named[index]),
                                         ('anonymous', mapping, anon[index])):
            uid = digest((pair+'/'+variant).encode())[:24]
            record = public(mutant, names, vectors, expected, readings)
            oracle = dict(target=names.get(info['target'], info['target']), line=line,
                          changed=changed, first=first)
            samples.append(dict(id=uid, family=family, pair=pair, variant=variant,
                                public_sha=save(out/'public'/f'{uid}.json', record),
                                oracle_sha=save(out/'oracle'/f'{uid}.json', oracle)))
    audit = dict(family=family, candidates=log, stimulus_sha=digest(b''.join(map(bytes, vectors))),
                 clean_sha=digest(sources[0].encode()), clean_response_sha=digest(bytes(expected)))
    receipt = dict(family=family, counts=dict(Counter(item['status'] for item in log)),
                   mutated_sites=len({item['line'] for item in log if item['status']=='accepted'}),
                   paired_instances=len(named), probes=len(rows),
                   audit_sha=save(out/'audit'/f'{family}.json', audit))
    return samples, receipt


def generate(out, jobs=3):
    parts = partitions()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for role in ('public', 'oracle', 'audit'):
        (out/role).mkdir(mode=0o700)
    families, samples = [], []
    with ProcessPoolExecutor(max_workers=jobs) as workers:
        for records, receipt in workers.map(family_batch, [(family, out) for family in sum(parts.values(), [])]):
            samples.extend(records)
            families.append(receipt)
    check(len(samples) == len({r['id'] for r in samples}), 'duplicate id')
    check(len(samples) == 2*len({r['pair'] for r in samples}), 'duplicate pair')
    summary = dict(seed=SEED, checkpoints=CYCLES, split_sha=SPLIT_SHA,
                   generator_sha=digest(Path(__file__).read_bytes()),
                   design_sha=digest(Path(__file__).with_name('corpus_designs.py').read_bytes()),
                   families=families, samples=samples)
    seal = save(out/'manifest.json', summary)
    print(seal, len(samples), 'paired presentations')
    check(len(samples) == 2 * PER_FAMILY * len(families), 'insufficient triggered unique defects')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=3, choices=range(1, 9))
    args = parser.parse_args()
    generate(args.out, args.jobs)
