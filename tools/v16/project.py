"""Offline, allowlisted RTL import. Filelists are data; no shell or build scripts."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import posixpath
import re
import shlex
import stat
import subprocess
import sys
import tempfile

IDENT = r'[A-Za-z_][A-Za-z_0-9]*'
VALUE = r"(?:[+-]?\d[\d_]*|[0-9]*'[sS]?[bodhBODH][0-9a-fA-F_]+|[A-Za-z_][A-Za-z_0-9]*)"
SCALE = r'(?:1|10|100)(?:[munpf]?s)/(?:1|10|100)(?:[munpf]?s)'
MAX_FILES = 20000
MAX_BYTES = 256 * (1 << 20)


def check(valid, reason):
    if not valid:
        raise ValueError(reason)


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':')).encode()


def relative(name, base='.'):
    check(isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9_./-]+', name)
          and not name.startswith(('/', '-')), 'unsafe input name')
    path = posixpath.normpath(posixpath.join(base, name))
    check(path != '..' and not path.startswith('../'), 'input outside public root')
    return path


def read_authorized(root, names, stage=None):
    """Open each component relative to a pinned directory. Never walk the tree."""
    root = Path(root).absolute()
    check(root.resolve(strict=True) == root and root.is_dir(), 'public root must not be a link')
    dir_flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    base = os.open(root, dir_flags)
    hashes, total = {}, 0
    try:
        for name in names:
            check(relative(name) == name, 'expected canonical input name')
            directory = os.dup(base)
            try:
                parts = name.split('/')
                for part in parts[:-1]:
                    nxt = os.open(part, dir_flags, dir_fd=directory)
                    os.close(directory)
                    directory = nxt
                fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(fd, 'rb') as handle:
                    info = os.fstat(handle.fileno())
                    check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'non-regular or linked input')
                    total += info.st_size
                    check(total <= MAX_BYTES, 'oversize public input')
                    data = handle.read(info.st_size+1)
                    check(len(data) == info.st_size, 'file changed during read')
            finally:
                os.close(directory)
            hashes[name] = sha256(data).hexdigest()
            if stage is not None:
                target = stage/name
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as f:
                    f.write(data)
    finally:
        os.close(base)
    return hashes


def inventory(config):
    check(isinstance(config, dict) and set(config) <= {
        'top','rtl_files','headers','filelists','argv','parameters','timescale'}, 'unsupported config')
    check(re.fullmatch(IDENT, config.get('top','')), 'invalid top')
    check(config.get('rtl_files') and isinstance(config.get('argv'), list), 'missing files or argv')
    names = []
    for kind, suffix in [('rtl_files', ('.v','.sv')), ('headers', ('.vh','.svh','.h','.sv','.v')),
                         ('filelists', ('.f','.F','.flist','.lst','.filelist','.txt'))]:
        entries = config.get(kind, [])
        check(isinstance(entries, list), 'expected file list')
        for path in entries:
            check(relative(path) == path and path.endswith(suffix), 'invalid compile input')
            names.append(path)
    check(len(names) == len(set(names)) <= MAX_FILES, 'duplicate or excess inputs')
    return names


def flatten(stage, config):
    """Normalize supported VCS switches before handing them to CompileManifest."""
    top = config['top']
    flat, used, seen, remaining = [], set(), set(), 100000
    lists = set(config.get('filelists', []))
    permitted = set(config['rtl_files'])
    params = {}
    scale = None

    def parameter(assignment):
        key, sep, val = assignment.partition('=')
        key = key.removeprefix(top+'.')
        check(sep and re.fullmatch(IDENT, key) and re.fullmatch(VALUE,val), 'invalid parameter')
        check(key not in params, 'duplicate parameter override')
        params[key] = val

    def timescale(value):
        nonlocal scale
        check(not scale and re.fullmatch(SCALE, value), 'bad or conflicting timescale')
        scale = value

    def parse(tokens, base='.', stack=()):
        nonlocal remaining
        check(len(stack) <= 32, 'filelist nesting too deep')
        remaining -= len(tokens)
        check(remaining >= 0, 'filelist expansion too large')
        words = iter(tokens)
        for arg in words:
            check(isinstance(arg, str), 'invalid filelist token')
            if arg in ('-f', '-F'):
                name = relative(next(words, ''), base)
                check(name in lists and name not in stack, 'unauthorized or recursive filelist')
                used.add(name)
                body = re.sub(r'/\*.*?\*/|//[^\n]*', ' ', (stage/name).read_text(), flags=re.S)
                lexer = shlex.shlex(body, posix=True)
                lexer.whitespace_split, lexer.quotes, lexer.escape = True, '"', ''
                parse(list(lexer), posixpath.dirname(name) if arg == '-F' else '.', (*stack, name))
            elif arg.startswith('+incdir+'):
                for part in arg[8:].split('+'):
                    dirname = relative(part, base)
                    check((stage/dirname).is_dir(), 'no authorized input in include directory')
                    flat.append('+incdir+'+dirname)
            elif arg.startswith('+define+'):
                for define in arg[8:].split('+'):
                    check(re.fullmatch(IDENT + '(?:=' + VALUE + ')?', define), 'unsupported macro')
                    flat.append('+define+'+define)
            elif arg in ('-pvalue','-P'):
                parameter(next(words, ''))
            elif arg.startswith('-pvalue+'):
                parameter(arg[8:])
            elif arg.startswith('-P') and len(arg)>2:
                parameter(arg[2:])
            elif arg == '-timescale' or arg.startswith('-timescale='):
                timescale(next(words, '') if arg == '-timescale' else arg.split('=',1)[1])
            else:
                name = relative(arg, base)
                check(name in permitted and name not in seen, 'unknown option, duplicate or unlisted source')
                seen.add(name)
                flat.append(name)

    for key,value in config.get('parameters', {}).items():
        parameter(f'{key}={value}')
    if config.get('timescale') is not None:
        timescale(config['timescale'])
    argv = config['argv']
    parse(argv[1:] if argv[:1] == ['vcs'] else argv)
    check(seen == permitted and used == lists, 'filelist or source missing from compile')
    # Literal, explicitly listed includes only. The mount contains no other project input.
    dirs = [a[8:] for a in flat if a.startswith('+incdir+')]
    hdl = permitted | set(config.get('headers', []))
    for name in hdl:
        body = re.sub(r'/\*.*?\*/|//[^\n]*', ' ', (stage/name).read_text(), flags=re.S)
        for line in body.splitlines():
            if '\x60include' not in line:
                continue
            m = re.fullmatch(r'\s*\x60include\s*"([^"]+)"\s*', line)
            check(m, 'unsupported include directive')
            paths = [relative(m[1], d) for d in [posixpath.dirname(name), *dirs]]
            check(any(p in hdl for p in paths), 'unlisted include')
    return dict(argv=flat, top=top, rtl_files=config['rtl_files'], parameters=params, timescale=scale)


def _worker():
    from pyslang import ast
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl, source_span

    root = Path('/snapshot')
    plan, hashes = json.load(sys.stdin)
    manifest = CompileManifest.from_vcs(root, **plan)
    manifest.hashes.update(hashes)
    driver, compilation, report = compile_rtl(root, manifest)
    check(manifest.hashes == hashes, 'unlisted elaboration input')
    if report['errors']:
        print(json.dumps(dict(rejected=sorted({row['code'] for row in report['diagnostics']
                                               if row['error']}))))
        return
    instances, generates = [], []

    def collect(node):
        if isinstance(node, ast.GenerateBlockSymbol):
            if node.isUninstantiated:
                return ast.VisitAction.Skip
            generates.append(node.hierarchicalPath)
        elif isinstance(node, ast.InstanceSymbol):
            instances.append(dict(instance=node.hierarchicalPath, module=node.definition.name,
                source=source_span(driver.sourceManager, root, node.definition),
                parameters={p.name: str(p.value) for p in node.body.parameters
                            if isinstance(p, ast.ParameterSymbol)},
                ports={p.name: p.type.bitWidth for p in node.body.portList}))

    tops = compilation.getRoot().topInstances
    check(len(tops) == 1 and tops[0].definition.name == manifest.top, 'top mismatch')
    tops[0].visit(collect)
    check(instances and len(instances) <= 100000, 'invalid instance count')
    report.update(instances=instances, generates=generates,
                  diagnostics=dict(Counter(row['code'] for row in report['diagnostics'])))
    print(json.dumps(report, sort_keys=True))


def inspect_project(root, config):
    """Seal exact inputs, elaborate a read-only snapshot, reject post-read drift."""
    from tools.v14.isolate import sandbox, ENV
    names = inventory(config)
    code = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        hashes = read_authorized(root, names, stage)
        plan = flatten(stage, config)
        mounts = {'/code/'+name: code/name for name in (
            'runtime/hardware/compile_manifest.py', 'runtime/hardware/rtl_ast.py',
            'tools/v16/project.py')}
        mounts['/snapshot'] = stage
        cmd = sandbox(mounts) + ['--chdir','/code','--',sys.executable,'-B','-c',
                                 'from tools.v16.project import _worker; _worker()']
        run = subprocess.run(cmd, env=ENV, input=canonical([plan, hashes]),
                             capture_output=True, timeout=120)
        check(run.returncode == 0, 'isolated elaboration failed')
        report = json.loads(run.stdout)
        if 'rejected' in report:
            raise ValueError('elaboration rejected ' + ', '.join(report['rejected']))
        check(read_authorized(root, names) == report['compile']['hashes'] == hashes, 'source drift')
    seal = sha256(canonical(dict(config=config, hashes=hashes))).hexdigest()
    return dict(schema='v16-project-1', seal=seal, **report)


def packet_config(root, with_bench=False):
    """Only use the public source index. Do not import expected values for RTL analysis."""
    with tempfile.TemporaryDirectory() as tmp:
        read_authorized(root, ['case.json'], Path(tmp))
        case = json.loads((Path(tmp)/'case.json').read_bytes())
    files = [*case['files']] + (['bench.sv'] if with_bench else [])
    cfg = dict(top='tb' if with_bench else case['top'], rtl_files=files,
               headers=case.get('headers', []), argv=['+incdir+.', *files])
    if with_bench:
        # Match the existing packet elaboration contract in tools.v14r5.brief.bind.
        cfg['timescale'] = '1ns/1ps'
    return cfg


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('root', type=Path)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--config', type=Path, help='Trusted operator-authored public allowlist')
    group.add_argument('--packet', action='store_true', help='Trust the public case.json source list')
    p.add_argument('--with-bench', action='store_true')
    p.add_argument('--verify', type=Path)
    opts = p.parse_args()
    check(not opts.with_bench or opts.packet, '--with-bench requires --packet')
    cfg = packet_config(opts.root, opts.with_bench) if opts.packet else json.loads(opts.config.read_bytes())
    report = inspect_project(opts.root, cfg)
    if opts.verify:
        check(report == json.loads(opts.verify.read_bytes()), 'project receipt mismatch')
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
