"""Audit frozen topology renames, stimuli and sealed decisions without simulation."""
from hashlib import sha256
import json
from itertools import zip_longest
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / 'docs/v1.13'
FIXTURES = ROOT / 'tools/v113/fixtures/topology'
SPLITS = ('public', 'private', 'stress')
VARIANTS = ('named', 'anonymous')
ARMS = tuple(f'{arm}{cap}' for cap in (24, 192) for arm in 'ABCD')
IDENT = re.compile(r'[A-Za-z_]\w*')
ALIAS = re.compile(r'n[0-9a-f]{6}')
UID = re.compile(r'[0-9a-f]{16}')
TOKEN = re.compile(
    r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\$[A-Za-z_]\w*|'
    r"\d+'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|[A-Za-z_]\w*|\s+|[\s\S]"
)
VECTOR = re.compile(r"(?m)^\s*vector_rom\[(\d+)\]\s*=\s*(\d+)'h([0-9a-fA-F]+);\s*$")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(payload):
    return sha256(payload).hexdigest()


def signature(value):
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                             allow_nan=False).encode())


def read(path):
    return path.read_bytes()


def renaming(named, anonymous):
    forward, reverse = {}, {}
    for a, b in zip_longest(TOKEN.findall(named), TOKEN.findall(anonymous)):
        if a is None or b is None:
            raise ValueError('DUT token counts differ')
        if IDENT.fullmatch(a) and IDENT.fullmatch(b):
            require(a == b or ALIAS.fullmatch(b), 'DUT contains a non-alias replacement')
            require(forward.setdefault(a, b) == b and reverse.setdefault(b, a) == a,
                    'DUT rename is not one-to-one')
        else:
            require(a == b, 'DUT contains a non-identifier change')
    return {a: b for a, b in forward.items() if a != b}


def normalized(source, aliases):
    return TOKEN.sub(lambda token: aliases.get(token[0], token[0]), source)


def stimulus(bench):
    words = []
    for position, (index, width, value) in enumerate(VECTOR.findall(bench)):
        bits, word = int(width), int(value, 16)
        require(int(index) == position and 0 < bits and word.bit_length() <= bits,
                'invalid vector index or width')
        words.append((bits, word))
    require(words and len({bits for bits, _ in words}) == 1, 'missing or mixed-width stimulus')
    return words


def candidate_rows(row, filename, source, aliases, common_file):
    if 'error' in row:
        return {}
    require(row['decisions'].keys() == set(ARMS), 'decision arm drift')
    lines = source.splitlines()
    candidates = {}
    for key, result in row['results'].items():
        edits = result['edits']
        require(signature(edits) == key and edits, 'unbound candidate edits')
        addresses = set()
        canonical = []
        for edit in edits:
            line = edit['line']
            require(edit['file'] == filename and type(line) is int and 1 <= line <= len(lines)
                    and line not in addresses and lines[line - 1].strip() == edit['before'],
                    'candidate anchor mismatch')
            addresses.add(line)
            canonical.append(dict(file=common_file, line=line,
                                  before=normalized(edit['before'], aliases),
                                  after=normalized(edit['after'], aliases)))
        candidates[key] = (signature(canonical),
                           (result['status'], result.get('wrong_bits'), result['simulations'],
                            result.get('outcomes')))
    attempted = {h for decision in row['decisions'].values() for h in decision.get('attempts', ())}
    require(attempted == candidates.keys(), 'candidate roster drift')
    return candidates


def compare_arm(arm, rows, candidates):
    decisions = [row.get('decisions', {}).get(arm, {'error': row.get('error')}) for row in rows]
    keys = [decision.get('attempts', []) for decision in decisions]
    cap = int(arm[1:])
    require(all(len(tried) == len(set(tried)) <= cap for tried in keys), 'attempt budget drift')
    sequences = [[(h, *pool[h]) for h in ids] for ids, pool in zip(keys, candidates, strict=True)]
    orders = [[edit for _, edit, _ in seq] for seq in sequences]
    statuses = [decision.get('status', decision.get('error')) for decision in decisions]
    compared = [{edit: outcome for _, edit, outcome in seq} for seq in sequences]
    overlap = compared[0].keys() & compared[1].keys()
    selected = [decision.get('selected') for decision in decisions]
    require(all(h is None or h in ids for h, ids in zip(selected, keys, strict=True)),
            'unattempted selection')
    selected_common = [pool[h][0] if h is not None else None
                       for h, pool in zip(selected, candidates, strict=True)]
    positional = sum(a == b for a, b in zip(*orders))
    mismatch = next(((i, a, b) for i, (a, b) in enumerate(zip_longest(*sequences), 1)
                     if (a is None or b is None or a[1:] != b[1:])), None)
    return dict(comparable=all('error' not in decision for decision in decisions),
                attempts=list(map(len, keys)), attempted_sha256=list(map(signature, keys)),
                canonical_edits_sha256=list(map(signature, orders)),
                canonical_trials_sha256=[signature([item[1:] for item in seq]) for seq in sequences],
                same_order=orders[0] == orders[1], positional_edit_matches=positional,
                common_edits=len(overlap), common_equal_status=sum(compared[0][h][0] == compared[1][h][0]
                                                                  for h in overlap),
                common_equal_wrong_bits=sum(compared[0][h][1] == compared[1][h][1] for h in overlap),
                common_equal_trial=sum(compared[0][h] == compared[1][h] for h in overlap),
                status=statuses, selected=selected, canonical_selected=selected_common,
                first_difference=None if mismatch is None else dict(
                    position=mismatch[0], attempts=[x[0] if x else None for x in mismatch[1:]],
                    canonical=[x[1] if x else None for x in mismatch[1:]],
                    measurements=[x[2] if x else None for x in mismatch[1:]]))


def audit(raw: Path) -> dict:
    """Return source-free evidence in named, anonymous order for each frozen pair."""
    data, run = raw / 'data/topology', raw / 'run/topology'
    freeze_path = FIXTURES / 'freeze.json'
    freeze_bytes = read(freeze_path)
    freeze = json.loads(freeze_bytes)
    seal_bytes = read(run / 'seal.json')
    require(seal_bytes == read(DOC / 'topology-seal.json'), 'published seal drift')
    seal = json.loads(seal_bytes)
    ticket_bytes = read(DOC / 'topology-preflight.json')
    require(digest(ticket_bytes) == seal['preflight'], 'unbound topology preflight')
    ticket = json.loads(ticket_bytes)

    def frozen_file(relative):
        path = data / relative
        require(not path.is_symlink(), 'symlink in topology evidence')
        blob = read(path)
        h = digest(blob)
        require(h == freeze['files'][relative] == ticket['files'][relative], 'topology fixture drift')
        return blob

    projects = json.loads(frozen_file('export/projects.json'))
    ids = json.loads(frozen_file('ids.json'))
    require(len(ids) == freeze['cases'] == 18 and len(set(ids)) == len(ids)
            and projects == ticket['projects'] and set(ids) == projects.keys() == seal['decisions'].keys()
            and all(UID.fullmatch(uid) for uid in ids), 'topology roster drift')
    groups, report = {}, {}
    for uid, project in projects.items():
        variant = project['variant']
        variants = groups.setdefault(project['repo'], {})
        require(project['kind'] == 'synthetic' and variant in VARIANTS and variant not in variants,
                'invalid topology provenance')
        variants[variant] = uid
    require(len(groups) == 9, 'topology pair count drift')
    for project, variants in sorted(groups.items()):
        require(variants.keys() == set(VARIANTS), 'missing topology variant')
        pair = [variants[v] for v in VARIANTS]
        cases = {split: [json.loads(frozen_file(f'{uid}/{split}/case.json')) for uid in pair]
                 for split in SPLITS}
        filenames = []
        for case in cases['public']:
            require(len(case['files']) == 1 and not case.get('headers'), 'unexpected topology layout')
            name = case['files'][0]
            require(Path(name).name == name and name == case['top'] + '.sv', 'unbound DUT filename')
            filenames.append(name)
        sources = [frozen_file(f'{uid}/public/{name}').decode()
                   for uid, name in zip(pair, filenames, strict=True)]
        aliases = renaming(*sources)
        require(aliases and aliases.get(cases['public'][0]['top']) == cases['public'][1]['top'],
                'missing DUT rename')
        split_records = {}
        for split, (a, b) in cases.items():
            named_case = dict(a, top=aliases.get(a['top']), files=[filenames[1]],
                              observe=aliases.get(a['observe'], a['observe']),
                              outputs=[aliases.get(n, n) for n in a['outputs']])
            require(named_case == b and a['files'] == [filenames[0]] and b['files'] == [filenames[1]],
                    'renamed case disagrees')
            bench_a, bench_b = [frozen_file(f'{uid}/{split}/bench.sv').decode() for uid in pair]
            vectors = stimulus(bench_a)
            require(normalized(bench_a, aliases) == bench_b and vectors == stimulus(bench_b)
                    and len(vectors) == len(a['expected']), 'renamed stimulus disagrees')
            split_records[split] = dict(points=len(vectors), input_bits=vectors[0][0],
                                        stimulus_sha256=signature(vectors),
                                        expected_sha256=signature(a['expected']))
        require(len({v['stimulus_sha256'] for v in split_records.values()}) == len(SPLITS),
                'duplicate split stimuli')

        rows = []
        for uid, filename in zip(pair, filenames, strict=True):
            row_bytes = read(run / f'{uid}.json')
            require(digest(row_bytes) == seal['decisions'][uid], 'sealed decision drift')
            row = json.loads(row_bytes)
            if 'error' not in row:
                require(row['inputs'] == {n: ticket['files'][f'{uid}/public/{n}']
                                          for n in (filename, 'case.json', 'bench.sv')},
                        'decision points to different public input')
            rows.append(row)
        candidates = [candidate_rows(row, file, source, alias, filenames[1])
                      for row, file, source, alias in zip(rows, filenames, sources, (aliases, {}), strict=True)]
        report[project] = dict(ids=pair, decision_sha256=[seal['decisions'][uid] for uid in pair],
                               renamed_identifiers=len(aliases), rename_sha256=signature(aliases),
                               public_rtl_sha256=[ticket['files'][f'{uid}/public/{name}']
                                                  for uid, name in zip(pair, filenames, strict=True)],
                               stimuli=split_records, arms={k: compare_arm(k, rows, candidates) for k in ARMS})
    counts = {}
    for arm in ARMS:
        comparable = [p['arms'][arm] for p in report.values() if p['arms'][arm]['comparable']]
        counts[arm] = dict(comparable=len(comparable),
                           same_order=sum(r['same_order'] for r in comparable),
                           same_measurements=sum(len(set(r['canonical_trials_sha256'])) == 1 for r in comparable))
    return dict(format=1, variant_order=list(VARIANTS), topology_freeze_sha256=digest(freeze_bytes),
                seal_sha256=digest(seal_bytes), pairs=report, counts=counts)
