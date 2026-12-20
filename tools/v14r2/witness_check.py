"""Independent public-only checker for R2 endpoint witnesses.

Replay the observed signal in VCD ticks. Resolve pending samples before applying
any changes at their timestamp, including multiple updates on the same edge.
"""
import json
from pathlib import Path

from vcd.reader import tokenize


def _require(condition, reason):
    if not condition:
        raise ValueError('endpoint witness: ' + reason)


def _bits(value, width):
    if type(value) is int:
        _require(0 <= value < 1 << width, 'vector overflow')
        return format(value, f'0{width}b')
    bits = str(value).lower()
    _require(0 < len(bits) <= width and set(bits) <= set('01xz'), 'invalid change')
    return bits.rjust(width, bits[0] if bits[0] in 'xz' else '0')


def _resolve(path, signal, ticks):
    pending = sorted(set(ticks), reverse=True)
    result = {}
    stack = []
    code = width = previous = None
    now = 0
    with path.open('rb') as stream:
        for token in tokenize(stream):
            kind, data = token.kind.name, token.data
            if kind == 'SCOPE':
                stack.append(data.ident)
            elif kind == 'UPSCOPE':
                _require(stack, 'unbalanced scope')
                stack.pop()
            elif kind == 'VAR' and '.'.join([*stack, data.reference]) == signal:
                _require(code is None and 0 < data.size <= 65536, 'ambiguous signal')
                code, width = data.id_code, data.size
            elif kind == 'ENDDEFINITIONS':
                _require(code is not None, 'missing signal')
            elif kind == 'CHANGE_TIME':
                _require(data >= now, 'time went backwards')
                now = data
                while pending and pending[-1] <= now:
                    _require(previous is not None, 'uninitialized sample')
                    result[pending.pop()] = previous
            elif kind in ('DUMPOFF','DUMPON'):
                raise ValueError('endpoint witness: discontinuous dump')
            elif kind in ('CHANGE_SCALAR','CHANGE_VECTOR') and data.id_code == code:
                bits = _bits(data.value, width)
                if previous is None or bits != previous[0]:
                    first = token.span.start.line
                    last = token.span.end.line - int(token.span.end.column == 1)
                    previous = bits, [first, max(first, last)]
    _require(not pending, 'sample beyond trace')
    return result


def check(folder: Path, report: dict) -> int:
    """Verify every supplied endpoint directly against the public checker and VCD."""
    folder = Path(folder)
    case = json.loads((folder/'case.json').read_text())
    events = report.get('events')
    _require(isinstance(events, list), 'events missing')
    used = set()
    for event in events:
        _require(isinstance(event, dict), 'bad event type')
        ix = event.get('scenario')
        _require(type(ix) is int and 0 <= ix < len(case['scenarios']) and ix not in used,
                 'duplicate or invalid scenario')
        used.add(ix)
        scenario = case['scenarios'][ix]
        _require(type(event.get('failed')) is bool and event['failed'] is scenario['failed'],
                 'checker outcome mismatch')
        _require(type(event.get('tick')) is int and event['tick'] == scenario['samples'][-1],
                 'not the checker endpoint')
        lines = event.get('vcd_lines')
        _require(isinstance(lines, list) and len(lines) == 2 and all(type(n) is int for n in lines),
                 'invalid reference')
    if not events:
        return 0
    observations = _resolve(folder/'trace.vcd', case['scope']+'.'+case['observe'],
                            (e['tick'] for e in events))
    for event in events:
        bits, lines = observations[event['tick']]
        _require(set(bits) <= set('01') and bits == event.get('actual'), 'unknown or wrong value')
        _require(lines == event['vcd_lines'], 'wrong source lines')
    return len(events)
