"""Offline design-lineage gate. Reads only manifest-listed public RTL, never elaborates it."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import re

from pyslang import BumpAllocator, Diagnostics, SourceManager
from pyslang.parsing import Lexer, TokenKind as K

POLICY = dict(version=1, window=9, min_tokens=96, min_body_tokens=48, min_windows=40,
              min_active=3, overlap_percent=85, larger_coverage_percent=55)
# Compiling the source would allow preprocessor includes to read unrelated files.
DIRECTIVES = frozenset('define undef ifdef ifndef elsif else endif include timescale '
                       'default_nettype pragma resetall celldefine endcelldefine'.split())
ACTIVE = {'=', '<=', '?', 'if', 'case', 'casex', 'casez', 'for', 'while', 'always',
          'always_ff', 'always_comb', 'always_latch', 'assign', 'generate'}
NAME = re.compile(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}')
REPO = re.compile(r'[\w.-]+/[\w.-]+', re.ASCII)


def _check(condition):
    if not condition:
        raise ValueError('invalid or incomplete design audit input')


def _hash(value):
    data = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    return sha256(data).hexdigest()


def opaque(key):
    """Only pseudonymous, domain-separated row handles appear in the report."""
    return _hash(['row', key])[:16]


def _read(folder, name):
    path = folder / name
    _check(not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1
           and path.stat().st_size <= 4 * 1024 * 1024)
    data = path.read_bytes()
    _check(b'\x00' not in data)
    return data


def _lex(text):
    sm, alloc, diagnostics = SourceManager(), BumpAllocator(), Diagnostics()
    lexer = Lexer(sm.assignText(text), alloc, diagnostics, sm)
    # A based number such as 8'hAE can end with a token lexed as an identifier.
    last_base = False
    suffix_offset = None
    while True:
        token = lexer.lex()
        kind, raw = token.kind, token.rawText
        if kind == K.EndOfFile:
            break
        _check(kind != K.Unknown)
        if (last_base or token.location.offset == suffix_offset) and kind in (K.Identifier, K.IntegerLiteral):
            yield raw.lower().replace('_', '')
            suffix_offset = token.location.offset + len(raw.encode())
        elif kind == K.Identifier or (kind == K.Directive and raw[1:] not in DIRECTIVES):
            yield (raw,)
        elif kind == K.StringLiteral:
            yield '"string"'
        else:
            yield raw
        last_base = kind == K.IntegerBase
    _check(not any(d.isError() for d in diagnostics))


def _units(text):
    """Module boundaries survive file and module reordering. Headers stay separate."""
    unit = []
    for token in _lex(text):
        if token in ('module', 'macromodule') and unit:
            yield unit
            unit = []
        unit.append(token)
        if token == 'endmodule':
            yield unit
            unit = []
    if unit:
        yield unit


@dataclass(frozen=True)
class _Unit:
    shape: str
    windows: frozenset
    statements: str
    substantial: bool


def _fingerprint(tokens):
    local = {}
    alpha = [local.setdefault(t, len(local)) if isinstance(t, tuple) else t for t in tokens]
    module = alpha[0] in ('module', 'macromodule') and ';' in alpha
    body = alpha[alpha.index(';') + 1:] if module else alpha
    # Window similarity is intentionally weaker than alpha-equivalence. It also
    # catches rearranged statements whose first-use numbering no longer agrees.
    masked = ['@id' if isinstance(t, int) else t for t in body]
    width = POLICY['window']
    windows = frozenset(tuple(masked[i:i + width]) for i in range(len(masked) - width + 1))
    substantive = (module and len(alpha) >= POLICY['min_tokens']
                   and len(body) >= POLICY['min_body_tokens'] and len(windows) >= POLICY['min_windows']
                   and sum(t in ACTIVE for t in body) >= POLICY['min_active'])
    # Moving adjacent assignments breaks many windows. Also compare the bag
    # of fragments, retaining multiplicity but making no equivalence claim.
    fragments, current = [], []
    if substantive:
        for t in masked:
            if t in ('begin', 'end', 'else', ';'):
                fragments.extend([tuple(current), (t,)])
                current = []
            else:
                current.append(t)
        fragments.append(tuple(current))
    return _Unit(_hash(alpha), windows if substantive else frozenset(),
                 _hash(sorted(fragments)), substantive)


@dataclass(frozen=True)
class _Design:
    key: str
    split: str
    repo: str
    lineage: str
    pair: str
    variant: str
    raw: str
    shape: str
    modules: tuple


def _design(row):
    _check(isinstance(row, dict))
    key, split, repo, lineage = (row[k] for k in ('id', 'split', 'repo', 'lineage'))
    _check(isinstance(key, str) and key.strip() and split in ('development', 'test'))
    _check(isinstance(repo, str) and (not repo or REPO.fullmatch(repo)))
    repo = repo.casefold().removesuffix('.git')
    _check(not repo or all(part not in ('', '.', '..') for part in repo.split('/')))
    _check(isinstance(lineage, str) and lineage.strip())
    pair, variant = row.get('pair'), row.get('variant')
    _check(pair is None or type(pair) in (str, int) and str(pair).strip())
    _check(variant is None or isinstance(variant, str) and variant.strip())
    folder = Path(row['public'])
    _check(folder.is_dir() and not folder.is_symlink())
    manifest = json.loads(_read(folder, 'case.json'))
    files, headers = manifest['files'], manifest.get('headers', [])
    _check(isinstance(files, list) and files and isinstance(headers, list))
    names = files + headers
    _check(len(names) <= 256 and all(isinstance(n, str) and NAME.fullmatch(n) and n != 'bench.sv'
           and n.endswith(('.sv', '.v', '.svh', '.vh', '.h')) for n in names)
           and len(names) == len(set(names)))
    raw, units = [], []
    for name in names:
        data = _read(folder, name)
        raw.append(sha256(data).hexdigest())
        units.extend(_fingerprint(t) for t in _units(data.decode('utf-8-sig')))
    _check(units)
    return _Design(opaque(key), split, repo, lineage.strip().casefold(),
                   '' if pair is None else str(pair).strip(), variant or '',
                   _hash(sorted(raw)), _hash(sorted(u.shape for u in units)),
                   tuple(u for u in units if u.substantial))


def _overlap(left, right):
    """Containment and coverage of larger module, using unrounded threshold tests."""
    best = None
    for a in left:
        for b in right:
            small, big = sorted((len(a.windows), len(b.windows)))
            if 100 * small < POLICY['larger_coverage_percent'] * big:
                continue
            n = len(a.windows & b.windows)
            if (100 * n >= POLICY['overlap_percent'] * small
                    and 100 * n >= POLICY['larger_coverage_percent'] * big):
                score = (round(n / small, 5), round(n / big, 5), n)
                best = max(score, best or score)
    return dict(smaller=best[0], larger=best[1], shared_windows=best[2]) if best else None


def _compare(a, b):
    strong, weak = [], []
    if a.repo and a.repo == b.repo:
        strong.append('same_repository')
    elif a.repo and a.repo.partition('/')[0] == b.repo.partition('/')[0]:
        weak.append('same_owner')
    if a.lineage == b.lineage:
        strong.append('same_lineage')
    if a.pair and a.pair == b.pair:
        strong.append('same_pair')
    overlap = None
    if a.raw == b.raw or a.shape == b.shape:
        kind = 'same_rtl' if a.raw == b.raw else 'renamed_or_reordered_rtl'
        if a.modules and b.modules:
            strong.append(kind)
        else:
            weak.append('short_or_template_' + kind)
    elif {m.shape for m in a.modules} & {m.shape for m in b.modules}:
        weak.append('shared_module')
    else:
        overlap = _overlap(a.modules, b.modules)
        if overlap:
            weak.append('similar_module')
        elif {m.statements for m in a.modules} & {m.statements for m in b.modules}:
            weak.append('reordered_statements')
    return strong, weak, overlap


def audit(rows):
    """Check cross-split sharing. Same-split siblings count once for test grouping."""
    designs = sorted((_design(r) for r in rows), key=lambda d: (d.split, d.key))
    _check(len({d.key for d in designs}) == len(designs))
    test = [d for d in designs if d.split == 'test']
    _check(0 < len(test) < len(designs))
    parent = {d.key: d.key for d in test}

    def root(key):
        while key != parent[key]:
            key = parent[key]
        return key

    blocking, review = [], []
    for a, b in combinations(designs, 2):
        if b.split == 'development':
            continue
        strong, weak, overlap = _compare(a, b)
        if a.split == 'test':
            if strong:
                parent[root(b.key)] = root(a.key)
            continue
        for reasons, findings in ((strong, blocking), (weak, review)):
            if reasons:
                item = dict(development=a.key, test=b.key, reasons=reasons)
                if overlap and findings is review:
                    item['overlap'] = overlap
                findings.append(item)
    groups = {}
    for d in test:
        groups.setdefault(root(d.key), []).append(d.key)
    counts = dict(development=len(designs) - len(test), test=len(test),
                  test_repositories=len({t.repo for t in test if t.repo}),
                  test_owners=len({t.repo.split('/')[0] for t in test if t.repo}),
                  test_clusters=len(groups), blocked_pairs=len(blocking), review_pairs=len(review))
    manifest = [[d.key, d.split, d.repo, d.lineage, d.pair, d.variant, d.raw, d.shape] for d in designs]
    return dict(status='BLOCKED' if blocking else 'REVIEW' if review else 'PASS',
                policy=dict(POLICY), manifest_sha256=_hash(manifest), counts=counts,
                blocking=blocking, review=review, test_clusters=sorted(groups.values()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    try:
        rows = json.loads(args.manifest.read_bytes())
        for row in rows:
            row['public'] = args.manifest.parent / row['public']
        result = audit(rows)
        content = json.dumps(result, sort_keys=True, indent=2) + '\n'
        if args.out:
            with args.out.open('x') as out:
                out.write(content)
        else:
            print(content, end='')
    except (KeyError, TypeError, ValueError, OSError, RuntimeError):
        parser.error('invalid input, unsupported source or output unavailable')
    return int(result['status'] == 'BLOCKED')


if __name__ == '__main__':
    raise SystemExit(main())
