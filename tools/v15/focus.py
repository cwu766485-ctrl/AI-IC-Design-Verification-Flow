"""Opt-in, source-bound first-mismatch investigation for trusted public RTL packets."""
import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from time import monotonic

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v14r4.brief import failures
from tools.v14r5.brief import bind
from tools.v14r5.packet import packet, sources
from tools.v14r6 import observe as ob
from tools.v15.cone import files_for_bits
from tools.v15.packing import observe_bits
from tools.v15.windows import window


def evidence(case, trace):
    """First failure, a nearby pass and novel failing bits. Do not infer clocks."""
    expected = case['expected']
    bad = failures(expected, trace)
    if not bad:
        return [], 'No mismatch at the supplied checkpoints.'
    first = bad[0]
    mask = 0
    examples = []
    for i in bad:
        diff = trace['values'][i] ^ expected[i]
        if diff & ~mask and len(examples) < 4:
            examples.append(i)
        mask |= diff
    _, contrast, _ = ob.contrast(case, trace)
    picked = set(examples)
    if first:
        picked.add(first-1)
    if contrast is not None:
        picked.add(contrast)
    first_diff = expected[first] ^ trace['values'][first]
    note = (f'First mismatch #{first}, XOR {first_diff:x}, {len(bad)}/{len(expected)} fail, '
            f'OR of all XORs {mask:x}. Checkpoint indices decimal, data hex, ? unknown. '
            'Samples need not be consecutive cycles or the same transaction.')
    return sorted(picked), note


def narrow(folder, case, trace):
    """Use only verified checker-to-port wiring. Keep the full R6 index for follow-up."""
    if not failures(case['expected'], trace):
        return {}, set(), 'clean'
    binding = bind(folder.resolve(), case)
    bits = observe_bits(folder, case, trace, binding=binding)
    if not bits:
        return {}, set(), 'unbound'
    first = failures(case['expected'], trace)[0]
    diff = case['expected'][first] ^ trace['values'][first]
    if sum(map(len, bits.values())) != diff.bit_count():
        return bits, set(), 'partial'
    if not set(bits) <= set(case.get('outputs', [case['observe']])):
        return {}, set(), 'undeclared'
    files, reason = files_for_bits(folder.resolve(), binding, bits)
    if not files <= set(sources(case)):
        return bits, set(), 'external'
    return bits, files, reason


def _numbered(folder, case, lines):
    chunks = []
    for name in sources(case):
        if not lines.get(name):
            continue
        content = (folder/name).read_text().splitlines()
        chunks.append('File '+name)
        chunks.extend(f'{i} {content[i-1].strip()}' for i in sorted(lines[name]))
    return '\n'.join(chunks)


def render(folder, trace, spec):
    seal = packet(folder)
    require(trace['inputs'] == seal, 'source changed')
    case = read(folder/'case.json')
    raw = ob.table(case, trace)
    selected, note = evidence(case, trace)
    bits, files, reason = narrow(folder, case, trace)
    # R6 is the conservative reference for unbound, truncated and oversized cones.
    baseline, old = ob.render(folder, trace, spec)
    prefix = [note]
    if bits:
        paths = ', '.join(f'{name}[{",".join(map(str, indices))}]' for name, indices in bits.items())
        if len(paths.encode()) <= 320:
            prefix.append('First differing output wiring only: '+paths+'.')
    if selected:
        pins = list(trace['pins'][selected[0]])
        rows = ['index actual expected xor | '+' '.join(pins)]
        for i in selected:
            a, b = trace['values'][i], case['expected'][i]
            row = ' '.join(ob.fmt(trace['pins'][i][n]) for n in pins)
            rows.append(f'{i} {a:x} {b:x} {a^b:x} | {row}')
        if len('\n'.join(rows).encode()) > 1536:
            rows = [line.split(' |')[0] for line in rows]
        prefix.extend(rows)
        first, other, delta = ob.contrast(case, trace)
        changes = ob.change_sites(trace, first, delta)
        if changes:
            prefix.append(f'Sampled changes vs preceding or passing #{other}. Possible sites only.'
                          if other is not None else 'Sampled changes vs preceding. Possible sites only.')
            prefix.extend(changes[:3])
    prefix.append('Use exact numbered lines. See trace.tsv and remaining RTL for omitted evidence.')
    prefix.append('Specification\n'+spec.strip() if len(spec.encode()) <= 4096 else 'Read spec.md.')
    intro = '\n'.join(prefix)+'\n'
    allowed = files | set(case.get('headers', []))
    lines = old['lines']
    mode = 'preserve'
    if files:
        # Only narrow when every connected source fits in full and can be
        # delivered together. Never silently cut the last file or priority tie.
        candidate = {}
        for name in sources(case):
            if name in allowed:
                candidate[name] = [i for i, s in enumerate((folder/name).read_text().splitlines(), 1)
                                   if s.strip() and not s.lstrip().startswith('//')]
        full = _numbered(folder, case, candidate)
        if len((intro+full).encode()) <= min(ob.MAX_BRIEF, len(baseline.encode())):
            lines, mode = candidate, 'connected-files'
    text = intro+_numbered(folder, case, lines)
    if len(text.encode()) > min(ob.MAX_BRIEF, len(baseline.encode())):
        text, lines, mode = baseline, old['lines'], 'legacy'
    require(packet(folder) == seal, 'source drift')
    return text, dict(mode=mode, reason=reason, lines=lines, bits=bits, selected=selected,
                      bytes=len(text.encode()), trace_sha=sha256(raw.encode()).hexdigest(),
                      traversal=trace['work'], original_mode=old['mode'])


def sites(folder, deps, signal):
    """All indexed writes and control references for one exact hierarchical identity."""
    matches = [entry for entry in deps if signal in (entry['signal'], entry['target'])]
    require(matches, 'no indexed site for that signal')
    lines = defaultdict(set)
    case = read(folder/'case.json')
    manifest = sources(case)
    for entry in matches:
        name, lo, hi = entry['span']
        require(name in manifest and 1 <= lo <= hi, 'bad site')
        require(hi-lo < ob.MAX_ROWS, 'site too large; use inspect-project read')
        lines[name].update(range(lo, hi+1))
    require(sum(map(len, lines.values())) <= ob.MAX_ROWS, 'too many sites; use paths.json')
    return _numbered(folder, case, lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    build = actions.add_parser('build')
    query = actions.add_parser('query')
    for p in (build, query):
        for name in ('packet', 'out'):
            p.add_argument('--'+name, type=Path, required=True)
    build.add_argument('--spec', type=Path, required=True)
    query.add_argument('--at', type=int, nargs='+', help='default: first divergence witnesses')
    query.add_argument('--columns', nargs='+', help='exact in.* or net.* names')
    query.add_argument('--sites', help='also show static references to this instance-qualified signal')
    args = parser.parse_args(argv)
    folder, out = args.packet, args.out
    seal = packet(folder)
    require(not out.resolve().is_relative_to(folder.resolve()), 'output inside packet')
    if args.action == 'build':
        out.mkdir(mode=0o700, parents=True)
        start = monotonic()
        spec = args.spec.read_bytes()
        trace = ob.record(folder)
        observed = monotonic()
        text, info = render(folder, trace, spec.decode())
        rendered = monotonic()
        require(trace['inputs'] == seal and digest(args.spec) == sha256(spec).hexdigest(), 'input drift')
        raw = ob.table(read(folder/'case.json'), trace)
        (out/'trace.tsv').write_bytes(raw.encode())
        (out/'brief.txt').write_bytes(text.encode())
        save(out/'paths.json', trace['dependencies'])
        save(out/'selection.json', dict(info, inputs=seal, spec=digest(args.spec),
             paths_sha=digest(out/'paths.json'), brief_sha=digest(out/'brief.txt')))
        save(out/'timing.json', dict(observation_seconds=observed-start,
             selection_seconds=rendered-observed, total_seconds=monotonic()-start))
        return
    info = read(out/'selection.json')
    require(seal == info['inputs'], 'input drift')
    raw = (out/'trace.tsv').read_bytes()
    require(sha256(raw).hexdigest() == info['trace_sha'], 'trace drift')
    text = window(raw.decode(), args.at or info['selected'], args.columns or ())
    if args.sites:
        require(digest(out/'paths.json') == info['paths_sha'], 'site drift')
        text += 'Possible sites only. No execution inferred.\n'
        text += sites(folder, read(out/'paths.json'), args.sites)+'\n'
    require(len(text.encode()) <= ob.PAGE_BYTES and packet(folder) == seal, 'over budget or input drift')
    print(text, end='')


if __name__ == '__main__':
    main()
