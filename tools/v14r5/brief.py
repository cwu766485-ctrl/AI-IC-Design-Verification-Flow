"""Optional public-only diagnostic brief for trusted multi-file RTL and a local checker."""
import argparse
from collections import defaultdict
from itertools import groupby
from pathlib import Path
import re
import shutil
import tempfile

from pyslang import ast

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl
from runtime.hardware.signal_dependency import references
from tools.v13.drivers import drivers
from tools.v13.portfolio import ShapeBuilder
from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v14r4.brief import MAX_BYTES, OBS, unpack, witnesses
from tools.v14r5.packet import BENCH, measure, packet, sources


def bind(folder, case):
    """Resolve the actual testbench specialization, including parameter overrides."""
    files = case['files'] + [BENCH]
    manifest = CompileManifest.from_vcs(folder, ['vcs', '+incdir+.', *files], 'tb',
                                        rtl_files=files, timescale='1ns/1ps')
    driver, comp, diag = compile_rtl(folder, manifest)
    require(not diag['errors'], 'elaboration failed')
    top, = comp.getRoot().topInstances
    instances = [s for s in top.body if isinstance(s, ast.InstanceSymbol)
                 and s.definition.name == case['top']]
    require(len(instances) == 1, 'ambiguous design instance')
    return driver, comp, instances[0]


def instrument(bench, dut):
    name = dut.name
    ports = [(p.name, p.type.bitWidth) for p in dut.body.portList
             if str(p.direction).endswith('.In') and p.type.isIntegral]
    if (not OBS.search(bench) or not re.fullmatch(r'[A-Za-z_]\w*', name)
            or sum(w+1 for _, w in ports) > 2048 or not ports):
        return bench, []
    fields = []
    for pin, width in ports:
        require(re.fullmatch(r'[A-Za-z_]\w*', pin) and width > 0, 'invalid input pin')
        sig = name + '.' + pin
        fields.append(f"((^{sig} === 1'bx) ? {width+1}'b0 : {{1'b1,{sig}}})")

    def augment(m):
        return '$display("OBS %0d %b",'+m[1]+',{'+','.join([m[2], *fields])+'});'
    return OBS.sub(augment, bench), ports


def record(folder):
    folder = folder.resolve(strict=True) if not folder.is_symlink() else folder
    seal = packet(folder)
    case = read(folder/'case.json')
    driver, comp, dut = bind(folder, case)
    bench, ports = instrument((folder/BENCH).read_text(), dut)
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp)/'input'
        shutil.copytree(folder, target)
        (target/BENCH).write_text(bench)
        raw, width = measure(target)
        trace = unpack(raw, width, ports)
        trace.update(observer=digest(target/BENCH), inputs=seal)
    require(packet(folder) == seal, 'source changed')
    return trace


def dependency_index(folder, case, driver, dut):
    """Index the actual design instance, retaining paths for downstream observers."""
    builder = ShapeBuilder(driver.sourceManager, folder)
    graph = builder.build(dut)

    def nets(node):
        if isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if not isinstance(node, ast.NetSymbol) or node.initializer is None:
            return
        expr = node.initializer
        loc = builder.span(expr)
        if not loc or loc['path'] not in sources(case):
            return
        targets, reads = [(node.hierarchicalPath, None)], references(expr)
        index = len(graph.constructs)
        graph.constructs.append(dict(kind='ASSIGNMENT', id=index, source=loc, guards=[],
                                     target_accesses=targets, reads=reads, sequential=False,
                                     targets=[node.hierarchicalPath], clocks=[], process=None,
                                     nonblocking=False))
        builder.connect(reads, targets, 'DATA', expr, assignment=index)

    dut.visit(nets)
    roots = [dut.hierarchicalPath + '.' + port for port in case.get('outputs', [case['observe']])]
    require(all(graph.nodes.get(k, {}).get('direction') == 'Out' for k in roots), 'unbound output')
    raw, work = drivers(graph, roots, depth=20, nodes=1200, edges=6000)
    return {k: v for k, v in raw.items() if k[0] in sources(case)}, work


def cone(folder, case):
    driver, comp, dut = bind(folder, case)
    raw, work = dependency_index(folder, case, driver, dut)
    return {k: v['priority'] for k, v in raw.items()}, work


def evidence(case, trace):
    expected = case['expected']
    indices = witnesses(expected, trace)
    pins = sorted(trace['pins'][0])
    out = ['Checkpoints in decimal, values in hex. Pin samples are at observation, not acceptance.',
           'Unknown pins use ?. Static dependencies do not establish execution.',
           'index actual expected xor | ' + ' '.join(pins)]
    for i in indices:
        row = trace['pins'][i]
        require(sorted(row) == pins, 'pin drift')
        inputs = ' '.join('?' if row[n] is None else format(row[n], 'x') for n in pins)
        v, e = trace['values'][i], expected[i]
        out.append(f'{i} {v:x} {e:x} {v^e:x} | {inputs}')
    return '\n'.join(out)


def render(folder, trace, spec):
    seal = packet(folder)
    require(trace['inputs'] == seal, 'evidence drift')
    folder = folder.resolve()
    case = read(folder/'case.json')
    notes = evidence(case, trace)
    prefix = 'Specification\n'+spec.strip()+'\nObserved evidence\n'+notes
    prefix += '\nRTL excerpts by file with original line numbers. Consult originals for omissions.'
    rows = {}
    for name in sources(case):
        rows[name] = {i: s.strip() for i, s in enumerate((folder/name).read_text().splitlines(), 1)
                      if s.strip() and not s.lstrip().startswith('//')}

    def emit(selected):
        pieces = [prefix]
        for name, lines in rows.items():
            numbers = sorted(selected.get(name, ()))
            if numbers:
                pieces.append('File '+name)
                pieces.extend(f'{n} {lines[n]}' for n in numbers)
        return '\n'.join(pieces)

    text = emit(rows)
    info = dict(mode='full', full_bytes=len(text.encode()), truncated=False)
    selected = {n: set(lines) for n, lines in rows.items()}
    if len(text.encode()) > MAX_BYTES:
        raw, work = cone(folder, case)
        info.update(mode='cone', **work)
        selected = defaultdict(set)
        # Admit whole priority ties. Exact writes/guards first, then adjacent context.
        budget = MAX_BYTES - len(prefix.encode())
        for radius in (0, 1, 2, 3):
            for _, same in groupby(sorted(raw, key=raw.get), key=raw.get):
                group = defaultdict(set)
                for name, lo, hi in same:
                    group[name].update(n for n in range(lo-radius, hi+radius+1)
                                       if n in rows[name] and n not in selected[name])
                cost = sum(len(f'\n{n} {rows[name][n]}'.encode()) for name in group for n in group[name])
                cost += sum(len(('\nFile '+n).encode()) for n in group if group[n] and not selected[n])
                if cost <= budget:
                    for name in group:
                        selected[name].update(group[name])
                    budget -= cost
        text = emit(selected)
        if len(text.encode()) > MAX_BYTES:
            selected = {}
            text = notes+'\nRead the specification and sources in the workspace.'
            info['mode'] = 'witness'
    require(len(text.encode()) <= MAX_BYTES, 'evidence too large')
    require(packet(folder) == seal, 'source drift')
    info.update(bytes=len(text.encode()), lines={n: sorted(v) for n, v in selected.items() if v})
    return text, info


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('packet', 'spec', 'out'):
        parser.add_argument('--'+key, type=Path, required=True)
    args = parser.parse_args(argv)
    require(not args.out.resolve().is_relative_to(args.packet.resolve()), 'output inside input')
    args.out.mkdir(mode=0o700, parents=True)
    trace = record(args.packet)
    text, info = render(args.packet, trace, args.spec.read_text())
    save(args.out/'trace.json', trace)
    save(args.out/'selection.json', info)
    (args.out/'brief.txt').write_text(text)
