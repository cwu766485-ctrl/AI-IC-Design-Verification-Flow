"""Post-score identifier sensitivity on historical public packets. No additional oracle."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from pyslang import BumpAllocator, Diagnostics, SourceManager
from pyslang.parsing import Lexer, TokenKind as K

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import measure, packet, sources
from tools.v110.evaluate import isolated
from tools.v113.freeze import DOC, WORKER, install
from tools.v113.guard import controls, screening


def tokens(text):
    """Token offsets are byte offsets. Do not rewrite the tail of a based number."""
    manager, alloc, diagnostics = SourceManager(), BumpAllocator(), Diagnostics()
    lexer = Lexer(manager.assignText(text), alloc, diagnostics, manager)
    # Some preprocessing arguments lex as ordinary identifiers (time
    # units, nettype, synthesis pragmas). They are not RTL signal names.
    raw = text.encode()
    protected_until = 0
    last_base, suffix = False, None
    while True:
        t = lexer.lex()
        if t.kind == K.EndOfFile:
            break
        pos, name = t.location.offset, t.rawText
        if t.kind == K.Directive and name[1:] in {
                'timescale', 'default_nettype', 'pragma', 'line', 'begin_keywords', 'end_keywords',
                'unconnected_drive', 'nounconnected_drive', 'include'}:
            stop = raw.find(b'\n', pos)
            protected_until = len(raw) if stop < 0 else stop
        if pos < protected_until:
            last_base = False
            continue
        if (last_base or pos == suffix) and t.kind in (K.Identifier, K.IntegerLiteral):
            suffix = pos + len(name.encode())
        elif t.kind == K.Identifier and re.fullmatch(r'[A-Za-z_]\w*', name):
            yield pos, name
        last_base = t.kind == K.IntegerBase


def rewrite(text, names):
    raw = text.encode()
    pieces, last = [], 0
    for start, name in tokens(text):
        end = start + len(name.encode())
        require(raw[start:end] == name.encode(), 'invalid offset')
        pieces.extend((raw[last:start], names.get(name, name).encode()))
        last = end
    return (b''.join(pieces) + raw[last:]).decode()


def transform(src, dst):
    case = read(src/'case.json')
    texts = {f: (src/f).read_bytes().decode() for f in [*sources(case), 'bench.sv']}
    macros = {m for t in texts.values() for m in re.findall(r'`(?:define\s+)?(\w+)', t)}
    used = {n for f in sources(case) for _, n in tokens(texts[f])}
    all_names = {n for s in texts.values() for _, n in tokens(s)}
    names = sorted(used - macros - {'tb'})
    aliases = {n: 'v' + sha256(('v113/rename/' + n).encode()).hexdigest()[:10] for n in names}
    inverse = {v: k for k, v in aliases.items()}
    require(len(inverse) == len(aliases) > 0 and not all_names & inverse.keys(), 'identifier collision')
    dst.mkdir(mode=0o700)
    for f, text in texts.items():
        altered = rewrite(text, aliases)
        require(rewrite(altered, inverse) == text, 'non-invertible transform')
        (dst/f).write_bytes(altered.encode())
    for field in ('top', 'observe'):
        case[field] = aliases[case[field]]
    case['outputs'] = [aliases[x] for x in case['outputs']]
    save(dst/'case.json', case)
    return inverse


def compare(before, after, inverse):
    def normalized(result, key, mapping):
        sequence, observed = [], []
        for h in result['decisions'][key]['attempts']:
            trial = result['results'][h]
            edits = [dict(e, before=rewrite(e['before'], mapping), after=rewrite(e['after'], mapping))
                     for e in trial['edits']]
            sequence.append(sha256(encoded(edits)).hexdigest())
            observed.append([trial['status'], trial.get('wrong_bits')])
        return sequence, observed
    rows = {}
    for key, original in before['decisions'].items():
        a, x = normalized(before, key, {})
        b, y = normalized(after, key, inverse)
        require(a == original['attempts'], 'edit digest drift')
        decision = after['decisions'][key]
        chosen = decision.get('selected')
        mapped = b[decision['attempts'].index(chosen)] if chosen else None
        rows[key] = dict(original=len(a), renamed=len(b), common=len(set(a) & set(b)),
                         same_order=a == b, same_outcomes=a == b and x == y,
                         same_decision=(mapped == original.get('selected') and
                                        decision['status'] == original['status']),
                         normalized=sha256(encoded(b)).hexdigest())
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('archive', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--jobs', type=int, default=4)
    args = p.parse_args()
    screening()
    controls()
    root, out = args.archive, args.output
    out.mkdir(mode=0o700)
    items = []
    for g in ('a', 'b'):
        ticket = read(DOC/f'{g}-preflight.json')
        for uid, q in ticket['checks'].items():
            items.append((g, uid, q['profile'], ticket['files']))
    with TemporaryDirectory() as tmp:
        code = Path(tmp)
        install(code)
        def one(item):
            g, uid, mode, files = item
            if mode == 'blocked':
                return uid, dict(status='PREFLIGHT_BLOCKED')
            src = root/'data'/g/uid/'public'
            trial = root/'run'/g/(uid+'.json')
            require(digest(trial) == read(DOC/f'{g}-seal.json')['decisions'][uid], 'decision drift')
            before = read(trial)
            require(mode == 'strict' and packet(src) == before['inputs'] ==
                    {p.split('/')[-1]: h for p,h in files.items() if p.startswith(uid+'/public/')},
                    'packet drift')
            try:
                dst = out / uid
                inverse = transform(src, dst)
                require(measure(src) == measure(dst), 'observation drift')
                after = isolated(dst, code, mode, WORKER)
                path = out / (uid+'.json')
                save(path, after)
                rows = compare(before, after, inverse)
                print(uid, 'measured', flush=True)
                return uid, dict(status='MEASURED', identifiers=len(inverse), arms=rows,
                                 public=packet(dst), decision=digest(path))
            except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
                print(uid, type(exc).__name__, str(exc)[-200:], flush=True)
                return uid, dict(status='ERROR', reason=type(exc).__name__)
        with ThreadPoolExecutor(args.jobs) as pool:
            rows = dict(pool.map(one, items))
    save(out/'alpha.json', dict(rows=rows, protocol=digest(DOC/'alpha-protocol.json'),
         solver=digest(DOC/'solver.json'), transform=digest(Path(__file__)),
         seals={g:digest(DOC/f'{g}-seal.json') for g in ('a','b')}))


if __name__ == '__main__':
    main()
