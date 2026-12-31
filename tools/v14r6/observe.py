"""Read-only checkpoint probes and bounded, source-bound RTL debugging evidence."""
import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import groupby
from pathlib import Path
import re
import shutil
import tempfile

from pyslang import ast

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v14r4.brief import OBS, failures, unpack, witnesses
from tools.v14r5.brief import bind, dependency_index
from tools.v14r5.packet import BENCH, measure, packet, sources

MAX_BRIEF = 18000
PAGE_BYTES = 8192
MAX_ROWS = 32
SIMPLE = re.compile(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*')


def sample_plan(dut, proofs):
    """Select only elaborated integral nets/variables. Admit ties as a whole."""
    pins = {p.name: p.type.bitWidth for p in dut.body.portList
            if str(p.direction).endswith('.In') and p.type.isIntegral}
    if sum(w+1 for w in pins.values()) > 2048 or any(not SIMPLE.fullmatch(p) for p in pins):
        pins = {}
    prefix = dut.hierarchicalPath + '.'
    available = {}

    def index(node):
        # Synthesized names for anonymous generate blocks vary by simulator.
        if isinstance(node, ast.GenerateBlockSymbol) and (
                node.isUninstantiated or not getattr(node.syntax, 'beginName', None)):
            return ast.VisitAction.Skip
        if not isinstance(node, (ast.NetSymbol, ast.VariableSymbol)):
            return
        name = node.hierarchicalPath
        if (name.startswith(prefix) and SIMPLE.fullmatch(name) and node.type.isIntegral
                and 0 < node.type.bitWidth <= 128 and name[len(prefix):] not in pins):
            available[name] = node.type.bitWidth

    dut.visit(index)
    best = {}
    for item in proofs.values():
        for name in (item['source'], item['target']):
            if name in available:
                key = item['priority']
                best[name] = min(best.get(name, key), key)
    probes = {}
    remaining = 768
    for _, tied in groupby(sorted(best, key=best.get), key=best.get):
        group = list(tied)
        cost = sum(available[n]+1 for n in group)
        if len(probes)+len(group) <= 32 and cost <= remaining:
            probes.update({n[len(prefix):]: available[n] for n in group})
            remaining -= cost
    return pins, probes


def instrument(bench, instance, pins, probes):
    """Unknown X/Z values carry a separate invalid flag. No drive or time advance."""
    if not OBS.search(bench) or not SIMPLE.fullmatch(instance):
        return bench, []
    fields = list(pins.items()) + list(probes.items())
    if not fields:
        return bench, []
    chunks = []
    for name, width in fields:
        require(SIMPLE.fullmatch(name) and width > 0, 'invalid observer')
        path = instance+'.'+name
        chunks.append(f"((^{path} === 1'bx) ? {width+1}'b0 : {{1'b1,{path}}})")

    def insert(m):
        return '$display("OBS %0d %b",'+m[1]+',{'+','.join([m[2], *chunks])+'});'
    return OBS.sub(insert, bench), fields


def record(folder, *, planner=None):
    """Elaborate and simulate once. No labels, historical patches or project rules."""
    seal = packet(folder)
    folder = folder.resolve()
    case = read(folder/'case.json')
    driver, comp, dut = bind(folder, case)
    proofs, work = dependency_index(folder, case, driver, dut)
    pins, probes = (planner or sample_plan)(dut, proofs)
    bench, fields = instrument((folder/BENCH).read_text(), dut.name, pins, probes)
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp)/'stim'
        shutil.copytree(folder, target)
        (target/BENCH).write_text(bench)
        raw, width = measure(target)
        trace = unpack(raw, width, fields)
        trace.update(inputs=seal, observer=digest(target/BENCH))
    if not fields:
        pins, probes = {}, {}
    trace['probes'] = [{name: row.pop(name) for name in probes} for row in trace['pins']]
    trace['pins'] = [{name: row[name] for name in pins} for row in trace['pins']]
    trace['root'] = dut.hierarchicalPath
    trace['work'] = work
    trace['dependencies'] = [
        dict(span=list(span), signal=p['source'].removeprefix(trace['root']+'.'),
             target=p['target'].removeprefix(trace['root']+'.'), priority=list(p['priority']))
        for span, p in sorted(proofs.items())]
    require(packet(folder) == seal, 'input drift')
    return trace


def fmt(v):
    return '?' if v is None else format(v, 'x')


def table(case, trace):
    """One physical line per checkpoint. sed -n '1p;12p' selects header and checkpoint 10."""
    expected = case['expected']
    failures(expected, trace)
    pins, probes = [list(trace[k][0]) for k in ('pins', 'probes')]
    header = ['index', 'actual', 'expected', 'xor', *('in.'+n for n in pins),
              *('net.'+n for n in probes)]
    require(all(SIMPLE.fullmatch(n) for n in header), 'invalid column')
    lines = ['\t'.join(header)]
    for i, (value, expected_i, row, net) in enumerate(zip(
            trace['values'], expected, trace['pins'], trace['probes'], strict=True)):
        require(row.keys() == set(pins) and net.keys() == set(probes), 'columns changed')
        fields = [value, expected_i, value ^ expected_i, *(row[n] for n in pins), *(net[n] for n in probes)]
        lines.append(str(i)+'\t'+'\t'.join(map(fmt, fields)))
    return '\n'.join(lines)+'\n'


def contrast(case, trace):
    """Compare the first mismatch with a passing observation sharing known input bits."""
    bad = failures(case['expected'], trace)
    if not bad:
        return None, None, {}
    first = bad[0]
    sample = trace['pins'][first]
    passing = set(range(len(trace['values']))) - set(bad)
    choices = []
    for i in passing:
        row = trace['pins'][i]
        pairs = [(v, row[k]) for k, v in sample.items() if v is not None and row[k] is not None]
        if pairs:
            choices.append((-len(pairs), sum((a ^ b).bit_count() for a, b in pairs), abs(i-first), i))
    previous = min(choices)[-1] if choices else None
    if previous is None:
        return first, None, {}
    delta = {}
    for name, value in trace['probes'][first].items():
        other = trace['probes'][previous][name]
        if value is not None and other is not None and value != other:
            delta[name] = [other, value]
    return first, previous, delta


def change_sites(trace, first, delta):
    """Attach sampled changes to possible source sites, never assert a fired guard."""
    if first is None:
        return []
    nearby = {}
    if first > 0:
        now, prev = trace['probes'][first], trace['probes'][first-1]
        nearby = {k: (prev[k], v) for k, v in now.items()
                  if prev[k] is not None and v is not None and prev[k] != v}
    lines = []
    used = set()
    for site in sorted(trace['dependencies'], key=lambda x: x['priority']):
        name = site['signal']
        if name in used or (name not in nearby and name not in delta):
            continue
        used.add(name)
        f, a, b = site['span']
        label = 'guard for '+site['target'] if site['priority'][2] else 'write'
        old, new = nearby.get(name) or delta[name]
        source = 'previous' if name in nearby else 'passing'
        lines.append(f'{name} {source} {old:x}->{new:x} {label} {f}:{a}-{b}')
        if len(lines) == 10:
            break
    return lines


def describe(case, trace):
    first, other, delta = contrast(case, trace)
    bad = failures(case['expected'], trace)
    selected = set(witnesses(case['expected'], trace))
    if other is not None:
        selected.add(other)
    notes = ['Checkpoint index decimal; data hex, ? unknown. Samples are at observation only.',
             'Failure count '+str(len(bad))+'/'+str(len(case['expected']))+'.']
    if first is not None:
        bits = trace['values'][first] ^ case['expected'][first]
        notes.append(f'First mismatch #{first}, XOR {bits:x}, least differing bit {(bits & -bits).bit_length()-1}.')
    names = list(trace['pins'][0])
    notes.append('index actual expected xor | '+' '.join(names))
    for i in sorted(selected):
        a, b = trace['values'][i], case['expected'][i]
        notes.append(f'{i} {a:x} {b:x} {a^b:x} | '+' '.join(fmt(trace['pins'][i][n]) for n in names))
    sites = change_sites(trace, first, delta)
    if sites:
        match = '' if other is None else f' or passing #{other}'
        notes.append(f'Net changes from previous{match} to #{first} with possible sites:')
        notes.extend(sites)
    notes.append('Static paths do not prove execution or timing. Read omitted lines only if needed.')
    return '\n'.join(notes), delta


def excerpts(folder, case, trace, delta, budget):
    """Prefer whole dependency groups, then expand around sites. Retain exact physical lines."""
    rows = {}
    for name in sources(case):
        rows[name] = {i: s.strip() for i, s in enumerate((folder/name).read_text().splitlines(), 1)
                      if s.strip() and not s.lstrip().startswith('//')}

    def emit(selected):
        chunks = []
        for name, lines in rows.items():
            included = sorted(selected.get(name, ()))
            if included:
                chunks.append('\nFile '+name)
                chunks.extend(f'\n{i} {lines[i]}' for i in included)
        return ''.join(chunks)
    full = emit(rows)
    if len(full.encode()) <= budget:
        return full, rows, 'full', len(full.encode())
    ranked = defaultdict(list)
    for entry in trace['dependencies']:
        maybe, depth, role = entry['priority']
        changed = entry['signal'] in delta or entry['target'] in delta
        ranked[maybe, (depth-1)//3, not changed, depth, role].append(entry['span'])
    chosen = defaultdict(set)
    for radius in (0, 1, 2, 4, 8):
        for key in sorted(ranked):
            block = defaultdict(set)
            for name, lo, hi in ranked[key]:
                for i in range(max(1, lo-radius), hi+radius+1):
                    if i in rows[name] and i not in chosen[name]:
                        block[name].add(i)
            cost = sum(len(f'\n{i} {rows[n][i]}'.encode()) for n in block for i in block[n])
            cost += sum(len(('\nFile '+n).encode()) for n in block if not chosen[n])
            if cost <= budget:
                for n in block:
                    chosen[n].update(block[n])
                budget -= cost
    return emit(chosen), chosen, 'slice', len(full.encode())


def render(folder, trace, spec):
    seal = packet(folder)
    require(trace['inputs'] == seal, 'source changed')
    case = read(folder/'case.json')
    notes, delta = describe(case, trace)
    intro = ('Use the numbered lines directly if sufficient. If more is needed, combine targeted reads '
             'in one command, e.g. nl -ba FILE | sed -n \'10,30p\' or a trace.tsv row (line index+2). '
             'Avoid dumping a whole trace.\n')
    prefix = intro+'Specification\n'+spec.strip()+'\n'+notes
    if len(prefix.encode()) > MAX_BRIEF//2:
        prefix = intro+'Consult spec.md for the full contract.\n'+notes
    if len(prefix.encode()) > MAX_BRIEF//2:
        prefix = intro+'Consult spec.md and the failing trace.tsv row.'
    text, rows, mode, total = excerpts(folder, case, trace, delta, MAX_BRIEF-len(prefix.encode()))
    result = prefix+text
    require(len(result.encode()) <= MAX_BRIEF and packet(folder) == seal, 'budget or source drift')
    info = dict(mode=mode, full_bytes=total, bytes=len(result.encode()), **trace['work'],
                lines={n: sorted(v) for n, v in rows.items() if v},
                probes=len(trace['probes'][0]), changed_probes=len(delta),
                trace_sha=sha256(table(case, trace).encode()).hexdigest())
    return result, info


def page(data, start, count, *, rtl=False):
    """Return complete records only. Reject requests outside the page or byte budget."""
    require(type(start) is int and type(count) is int and 1 <= count <= MAX_ROWS, 'page size')
    lines = data.splitlines()
    first = 1 if rtl else 0
    offset = start-first if rtl else start+1
    require(first <= start and offset < len(lines), 'page start')
    chosen = lines[offset:offset+count]
    out = ([f'{start+i} {line}' for i, line in enumerate(chosen)] if rtl else [lines[0], *chosen])
    text = '\n'.join(out)+'\n'
    require(len(text.encode()) <= PAGE_BYTES, 'page too large; request fewer lines')
    return text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    build = sub.add_parser('build')
    view = sub.add_parser('read')
    for p in (build, view):
        for key in ('packet', 'out'):
            p.add_argument('--'+key, required=True, type=Path)
    build.add_argument('--spec', type=Path, required=True)
    view.add_argument('--file', help='manifest RTL file; omit for checkpoints')
    view.add_argument('--start', type=int, required=True)
    view.add_argument('--count', type=int, default=8)
    args = parser.parse_args(argv)
    folder, out = args.packet, args.out
    seal = packet(folder)
    require(not out.resolve().is_relative_to(folder.resolve()), 'output inside packet')
    if args.command == 'build':
        out.mkdir(mode=0o700, parents=True)
        trace = record(folder)
        text, info = render(folder, trace, args.spec.read_text())
        (out/'trace.tsv').write_text(table(read(folder/'case.json'), trace))
        (out/'brief.txt').write_text(text)
        save(out/'selection.json', dict(info, inputs=seal, spec=digest(args.spec)))
        save(out/'paths.json', trace['dependencies'])
    else:
        info = read(out/'selection.json')
        require(info['inputs'] == seal, 'packet drift')
        if args.file is not None:
            require(args.file in sources(read(folder/'case.json')), 'unknown source')
            content = (folder/args.file).read_text()
        else:
            require(digest(out/'trace.tsv') == info['trace_sha'], 'trace drift')
            content = (out/'trace.tsv').read_text()
        print(page(content, args.start, args.count, rtl=args.file is not None), end='')
