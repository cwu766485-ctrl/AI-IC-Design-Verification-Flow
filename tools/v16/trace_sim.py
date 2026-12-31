"""Isolated, disposable RTL experiments. Never dispatch from a two-run repair arm.

Supported contract: trusted flat V1.5 packet with a single tb module, simple
OBS site(s), clean clock starting at zero and data stable before rising edges.
Writes use nonblocking semantics in one clock domain. A force experiment holds
one explicitly specified internal wire for one falling-to-falling interval.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import shutil

from pyslang import ast

from tools.v14r2.isolation import digest, read
from tools.v14r2.spectrum import encoded, require
from tools.v14r3.engine import effects
from tools.v14r4.brief import OBS, unpack
from tools.v14r5.brief import bind
from tools.v14r5.packet import BENCH, measure, packet
from tools.v14r6.observe import SIMPLE
from tools.v16.trace_edges import EdgeLog, unknown

_PREFIX = '_aic16_'


def _prepare(folder, clock, names):
    seal = packet(folder)
    case = read(folder/'case.json')
    bench = (folder/BENCH).read_text()
    require(_PREFIX not in bench and OBS.search(bench) and
            len(re.findall(r'\bmodule\b', bench)) == 1 and
            re.search(r'\bendmodule\s*\Z', bench), 'need simple single bench')
    driver, comp, dut = bind(folder.resolve(), case)
    prefix = dut.hierarchicalPath + '.'
    require(SIMPLE.fullmatch(dut.name) and all(SIMPLE.fullmatch(n) for n in names+[clock]),
            'unsupported path')
    widths, wires, ports = {}, set(), set()

    def visit(node):
        if isinstance(node, ast.GenerateBlockSymbol) and node.isUninstantiated:
            return ast.VisitAction.Skip
        if isinstance(node, ast.InstanceSymbol):
            for p in node.body.portList:
                ports.add((node.hierarchicalPath+'.'+p.name).removeprefix(prefix))
        if isinstance(node, (ast.NetSymbol, ast.VariableSymbol)) and node.type.isIntegral:
            path = node.hierarchicalPath
            if path.startswith(prefix):
                name = path.removeprefix(prefix)
                widths[name] = node.type.bitWidth
                if isinstance(node, ast.NetSymbol):
                    wires.add(name)

    dut.visit(visit)
    require(widths.get(clock) == 1 and all(0 < widths.get(n, 0) <= 1024 for n in names),
            'unbound signal')
    return seal, case, bench, dut.name, {n: widths[n] for n in names}, wires-ports


def _run(folder, seal, bench, number=None):
    require(packet(folder) == seal, 'input drift')
    with TemporaryDirectory() as tmp:
        target = Path(tmp)/'copy'
        shutil.copytree(folder, target)
        require(packet(target) == seal, 'copy drift')
        (target/BENCH).write_text(bench)
        if number is not None:
            case = read(target/'case.json')
            case['expected'] = [0]*number
            (target/'case.json').write_bytes(encoded(case))
        values, width = measure(target)
        sha = digest(target/BENCH)
    require(packet(folder) == seal, 'input drift')
    return values, width, sha


def _sample(signal, width):
    return f"((^{signal} === 1'bx) ? {width+1}'b0 : {{1'b1,{signal}}})"


def capture(folder, *, clock, reset, names, count, reset_level=1):
    """Record every pre-NBA edge. The expected edge count is checked by parse()."""
    require(type(count) is int and 0 < count <= 8192, 'edge count')
    names = list(dict.fromkeys([reset, *names]))
    seal, _, bench, dut, widths, _ = _prepare(folder, clock, names)
    require(widths[reset] == 1 and sum(w+1 for w in widths.values()) < 4096, 'probe width')
    fields = ','.join(_sample(dut+'.'+name, w) for name, w in widths.items())
    monitor = f"""
integer _aic16_i = 0;
always @(posedge {dut}.{clock}) begin
    $display("OBS %0d %b", _aic16_i, {{1'b1,{fields}}});
    _aic16_i = _aic16_i + 1;
end
endmodule
"""
    modified = OBS.sub('begin end', bench).rsplit('endmodule', 1)[0]+monitor
    raw, bits, sha = _run(folder, seal, modified, count)
    obs = unpack(raw, bits, list(widths.items()))
    require(obs['values'] == [1]*count and obs['width'] == 1, 'capture marker')
    log = EdgeLog(clock, reset, widths, tuple(enumerate(obs['pins'])), reset_level)
    return log, dict(inputs=seal, monitor=sha, edges=count, clock=clock, reset=reset,
                     reset_level=reset_level, widths=widths, phase='pre-NBA', simulations=1)


def intervene(folder, *, clock, signal, edge, value):
    """Three separate simulations. Do not infer a patch or a unique cause."""
    seal, case, bench, dut, widths, wires = _prepare(folder, clock, [signal])
    width = widths[signal]
    require(signal in wires and signal != clock, 'force internal wire only')
    require(type(edge) is int and 1 <= edge < 8192
            and type(value) is int and 0 <= value < 1 << width, 'force bounds')
    path = dut+'.'+signal
    tick = dut+'.'+clock
    expected = case['expected']
    base, nbits = measure(folder)
    require(nbits+width+5 <= 4096, 'observation size')
    report = dict(inputs=seal, clock=clock, signal=signal, edge=edge, value=value,
                  simulations=3, observers=[])
    results = []
    for forced in (False, True):
        start = f"force {path} = {width}'d{value};" if forced else ''
        stop = f'release {path};' if forced else ''
        # Both simulations share a monitor. Extra bits prove that a falling edge
        # after the target occurred and the new value was seen on the target.
        monitor = f"""
integer _aic16_i = 0;
reg [1:0] _aic16_phase = 0;
reg [{width}:0] _aic16_seen = 0;
initial begin
    repeat ({edge}) @(posedge {tick});
    @(negedge {tick});
    {start}
    _aic16_phase = 1;
    @(negedge {tick});
    {stop}
    _aic16_phase = 2;
end
always @(posedge {tick}) begin
    if (_aic16_i == {edge} && _aic16_phase == 1)
        _aic16_seen = {_sample(path, width)};
    _aic16_i = _aic16_i + 1;
end
endmodule
"""
        def augment(m):
            return ('$display("OBS %0d %b",'+m[1]+',{'+m[2]+',_aic16_phase,_aic16_seen});')
        modified = OBS.sub(augment, bench).rsplit('endmodule', 1)[0]+monitor
        raw, bits, sha = _run(folder, seal, modified)
        require(bits == nbits+width+3, 'observation drift')
        report['observers'].append(sha)
        outputs = [v >> (width+3) for v in raw]
        final = raw[-1]
        phase = (final >> (width+1)) & 3
        seen = final & ((1 << width)-1) if final & (1 << width) else None
        results.append((outputs, phase, seen))
    (control, a, original), (altered, b, forced) = results
    require(control == base, 'control simulation drift')
    report['original'] = original
    if a != 2 or b != 2 or original is None or original == value or forced != value:
        return dict(report, **unknown('untested, unchanged or unreleased drive'))
    report.update(effects(expected, control, altered))
    report['deltas'] = [dict(index=i, original=x, intervened=y, expected=expected[i])
                        for i, (x, y) in enumerate(zip(control, altered, strict=True)) if x != y]
    return dict(report, status='INTERVENTION_ONLY')
