"""Read only public mechanism packets. No fixture or evaluation imports."""
from pathlib import Path
import json
import sys

from runtime.hardware_debug import HardwareDebug
from runtime.waveform import read_vcd
from runtime.waveform.clock_mapper import ClockMapper
from runtime.waveform.protocol_checker import handshake
from tools.v13.drivers import drivers
from tools.v13.monitor import bind
from tools.v13.portfolio import elaborate


def read(path):
    return json.loads(path.read_text())


def static_probe(root, roles):
    debug = HardwareDebug(root, read(root/'config.json'))
    if roles is None:
        binding, _ = bind(debug, alpha=True)
        if not binding:
            return dict(status='UNBOUND')
        wait, request, citation = binding
        debug.store.resolve(citation)
    else:
        # An explicit map must select one scalar input and one scalar output.
        wait, request = roles.get('wait'), roles.get('request')
        for name, direction in ((wait, 'Out'), (request, 'In')):
            node = debug.graph.nodes.get(name, {})
            if (not name or name.rpartition('.')[0] != debug.config['compile']['top']
                    or node.get('direction') != direction or node.get('width') != 1):
                return dict(status='UNBOUND')
    graph = elaborate(root/'source', debug.config['compile'])
    stream, work = drivers(graph, [wait])
    return dict(status='STATIC_HYPOTHESIS', wait=wait, request=request, spans=sorted(stream),
                possible=[s for s in sorted(stream) if stream[s]['possible']], work=work)


def waveform_probe(root, roles):
    # No automatic role discovery for untyped VCDs. Reject a cross-domain
    # ready/valid contract until a synchronizer or sampling relation is given.
    if roles is None:
        return dict(status='UNBOUND')
    wave = read_vcd(root/'trace.vcd')
    clocks = ClockMapper(wave, roles['clocks'])
    if len(clocks.domains) != 1:
        return dict(status='UNKNOWN_CDC', domains=len(clocks.domains))
    contract = roles['handshake']
    domain = contract['domain']
    if not clocks.edges[domain] or clocks.uncertain[domain]:
        return dict(status='UNKNOWN_CLOCK')
    events = [event['type'] for event in handshake(wave, clocks, contract)]
    if 'UNKNOWN' in events:
        status = 'UNKNOWN'
    elif 'STABILITY_VIOLATION' in events:
        status = 'VIOLATION'
    else:
        status = 'NO_OBSERVED_STABILITY_VIOLATION'
    return dict(status=status, events=events)


def probe(root, roles=None):
    if (root/'trace.vcd').is_file():
        return waveform_probe(root, roles)
    return static_probe(root, roles)


if __name__ == '__main__':
    packets = Path('/packets')
    explicit = Path('/roles.json')
    maps = read(explicit) if explicit.is_file() else None
    order = sorted(read(packets/'public.json'), reverse=sys.argv[1] == 'reverse')
    result = {n: probe(packets/n, maps[n] if maps is not None else None) for n in order}
    print(json.dumps(result, sort_keys=True, separators=(',', ':')))
