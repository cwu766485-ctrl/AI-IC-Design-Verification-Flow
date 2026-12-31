"""Bounded follow-up on existing V1.5 observations. No simulator or oracle access.

Only consume the dictionary obtained from observe.record on a sealed case.
The caller owns the packet/digest check. Indices are checker samples, never
assumed to be edges, machine states or transactions. Use trace_edges for those.
"""
from tools.v14r4.brief import failures
from tools.v14r6.observe import SIMPLE, contrast, fmt


def _bounded(header, lines, cap=900):
    out = header
    for line in lines:
        if len((out+'\n'+line).encode()) <= cap:
            out += '\n'+line
    return out if out != header else ''


def _sites(case, trace, name):
    files = {*case['files'], *case.get('headers', [])}
    for d in sorted(trace['dependencies'], key=lambda x: x['priority']):
        if name not in (d['signal'], d['target']):
            continue
        f, lo, hi = d['span']
        if f not in files or not (type(lo) is type(hi) is int and 1 <= lo <= hi):
            raise ValueError('unbound dependency')
        role = 'condition' if d['priority'][2] else 'assignment'
        yield f'{f}:{lo}-{hi} {role} for {d["target"]}'


def probe_history(case, trace, signal, indices):
    """Return whole rows and at least one associated site, or no evidence."""
    indices = list(indices)
    probes = trace['probes']
    if (not 1 <= len(indices) <= 8 or len(probes) != len(case['expected'])
            or any(type(i) is not int or not 0 <= i < len(probes) for i in indices)
            or indices != sorted(set(indices)) or not SIMPLE.fullmatch(signal)
            or any(signal not in probes[i] for i in indices)):
        raise ValueError('invalid sample query')
    if all(probes[i][signal] is None for i in indices):
        return ''
    row = ' '.join(f'#{i}={fmt(probes[i][signal])}' for i in indices)
    title = (f'{signal} at checker samples (hex, ? unknown): {row}\n'
             'Static references only. No write, clock or transaction inferred.')
    return _bounded(title, _sites(case, trace, signal), cap=740)


def actions(case, trace):
    """Five optional, public-evidence-only follow-ups. Missing evidence is omitted."""
    bad = failures(case['expected'], trace)
    if not bad:
        return {}
    first, passing, delta = contrast(case, trace)
    probes, actual = trace['probes'], trace['values']
    expected = case['expected']
    if len(probes) != len(expected):
        raise ValueError('probe count')
    now = probes[first]
    mask = actual[first] ^ expected[first]
    options = {}

    def add(name, header, rows):
        evidence = _bounded(header, rows)
        if evidence:
            options[name] = evidence

    add('bits', f'Checkpoints before and at first mismatch #{first}, hex. '
        f'Masked to first differing bits {mask:x}.',
        (f'#{i} observed {actual[i]&mask:x} expected {expected[i]&mask:x}'
         for i in range(max(0, first-7), first+1)))
    if passing is not None:
        add('contrast', f'Passing #{passing} vs failing #{first}. Sampled net differences, '
            'hex. Transactions may differ.',
            (f'{name} {a:x}->{b:x}' for name, (a, b) in delta.items()))
    history, transitions, controls = [], [], []
    for name, value in now.items():
        if value is None:
            continue
        # Stop at any missing sample. Crossing X/Z would invent persistence.
        j = first-1
        while j >= 0 and probes[j][name] == value:
            j -= 1
        if j >= 0 and probes[j][name] is not None:
            history.append(f'{name} #{j}={probes[j][name]:x} -> #{j+1}={value:x}')
        if first < 2 or (prev := probes[first-1][name]) is None:
            continue
        for t in range(first-2, -1, -1):
            other = probes[t+1][name]
            if probes[t][name] == prev and other is not None and other != value:
                transitions.append(f'{name} #{t}->#{t+1} {prev:x}->{other:x}, '
                                   f'#{first-1}->#{first} {prev:x}->{value:x}')
                break
    for d in sorted(trace['dependencies'], key=lambda x: x['priority']):
        name = d['signal']
        if not d['priority'][2]:
            continue
        earlier = first-1 if first else passing
        if earlier is None:
            continue
        a, b = (trace['pins'][i].get(name, probes[i].get(name)) for i in (earlier, first))
        if a is None or b is None or a == b:
            continue
        f, lo, hi = d['span']
        if f not in [*case['files'], *case.get('headers', [])] or not 1 <= lo <= hi:
            raise ValueError('unbound dependency')
        controls.append(f'{name} #{earlier}={a:x} -> #{first}={b:x} '
                        f'{f}:{lo}-{hi} for {d["target"]}')
    add('history', f'Last observed changes up to #{first} in hex. Samples do not identify writes.', history)
    add('transition', 'Same sampled value, different successor (hex). Checkpoints may skip cycles.',
        transitions)
    add('guard', 'Changed values at static control references (hex). No branch execution inferred.',
        controls)
    return options
