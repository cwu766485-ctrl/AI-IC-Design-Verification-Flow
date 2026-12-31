"""Fixed flat source manifests and isolated multi-file simulation, without agent access."""
from collections import defaultdict
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess
import sys

from tools.v14.isolate import sandbox
from tools.v14r2.isolation import digest, read
from tools.v14r2.spectrum import encoded, require
from tools.v14r3.agent import POLICY
from tools.v14r3.engine import check_case, parse
from tools.v14r4.repair import TEXT, materialize, record

SCHEMA = record(dict(root_cause=TEXT, edits=dict(type='array', items=record(dict(
    file=TEXT, line={'type': 'integer'}, before=TEXT, after=TEXT)))))
NAME = re.compile(r'[A-Za-z_0-9][A-Za-z_0-9.-]{0,127}')
BENCH = 'bench.sv'
OBS_DESCRIPTOR = ContextVar('obs_descriptor', default=None)


def sources(case):
    return case['files'] + case.get('headers', [])


def packet(folder):
    """Only flat regular files. No filelists, arbitrary include paths or compiler options."""
    require(folder.is_dir() and not folder.is_symlink(), 'invalid root')
    children = list(folder.iterdir())
    require(len(children) <= 258, 'too many inputs')
    for path in children:
        require(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1
                and path.stat().st_size <= 4*1024*1024, 'invalid input')
    require((folder/'case.json').is_file(), 'missing case')
    case = read(folder/'case.json')
    required = {'top', 'observe', 'expected', 'files'}
    require(isinstance(case, dict) and required <= case.keys() <= required | {'headers', 'outputs'},
            'manifest keys')
    check_case({k: case[k] for k in ('top', 'observe', 'expected')}, read(POLICY)['limits'])
    outputs = case.get('outputs', [case['observe']])
    require(isinstance(outputs, list) and 0 < len(outputs) <= 128
            and all(isinstance(x, str) and re.fullmatch(r'[A-Za-z_]\w*', x) for x in outputs)
            and len(set(outputs)) == len(outputs), 'observation list')
    for key, allowed in [('files', ('.v', '.sv')), ('headers', ('.vh', '.svh', '.h', '.v'))]:
        group = case.get(key, [])
        require(isinstance(group, list) and all(isinstance(f, str) and NAME.fullmatch(f)
                and f.endswith(allowed) and f != BENCH for f in group), 'invalid source name')
    names = sources(case)
    require(case['files'] and len(set(names)) == len(names)
            and {p.name for p in children} == {*names, BENCH, 'case.json'}, 'file set')
    return {p.name: digest(p) for p in children}


def identity(folder):
    seal = packet(folder)
    return sha256(encoded({n: seal[n] for n in sources(read(folder/'case.json'))})).hexdigest()


def apply_answer(folder, answer):
    packet(folder)
    require(isinstance(answer, dict) and set(answer) == {'root_cause', 'edits'}
            and isinstance(answer['edits'], list) and 0 < len(answer['edits']) <= 32, 'answer')
    editable = sources(read(folder/'case.json'))
    grouped = defaultdict(list)
    for edit in answer['edits']:
        require(isinstance(edit, dict) and set(edit) == {'file', 'line', 'before', 'after'}
                and edit['file'] in editable, 'edit outside manifest')
        grouped[edit['file']].append({k: edit[k] for k in ('line', 'before', 'after')})
    # Validate every file before changing the disposable candidate directory.
    changes = {n: materialize((folder/n).read_bytes().decode(), dict(
        root_cause=answer['root_cause'], edits=edits)) for n, edits in grouped.items()}
    for n, text in changes.items():
        (folder/n).write_bytes(text.encode())
    return identity(folder)


_WORKER = """
import resource, subprocess, sys, re
resource.setrlimit(resource.RLIMIT_FSIZE, (8388608, 8388608))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
resource.setrlimit(resource.RLIMIT_AS, (2147483648, 2147483648))
separate = sys.argv[1] == 'descriptor'
files = sys.argv[2:] if sys.argv[1] in ('descriptor','stdout') else sys.argv[1:]
subprocess.run(['iverilog','-g2012','-I/input','-s','tb','-o','sim',*files],
               check=True,timeout=12,stdout=subprocess.DEVNULL)
with open('raw','wb') as f:
    if separate:
        with open('messages','wb') as log:
            subprocess.run(['vvp','-N','sim'],check=True,timeout=12,stdout=log,stderr=f)
        with open('messages','rb') as log:
            if re.search(b'(?i)(?:fatal|error|assertion|failed|OBS )',log.read()):
                raise ValueError('unexpected simulation diagnostics')
    else:
        subprocess.run(['vvp','-N','sim'],check=True,timeout=12,stdout=f)
with open('raw','rb') as f:
    sys.stdout.buffer.write(f.read())
"""


def measure(folder):
    adapter = OBS_DESCRIPTOR.get()
    if adapter is None:
        return _measure(folder)
    # For explicit evaluation contexts only. Route bench observations to their
    # own stream without mutating any source, stimulus, timing or expectation.
    from tempfile import TemporaryDirectory
    original = packet(folder)
    with TemporaryDirectory() as tmp:
        target = Path(tmp)/'fixture'
        shutil.copytree(folder,target)
        (target/BENCH).write_text(adapter((target/BENCH).read_text()))
        output = _measure(target,separate=True)
    require(packet(folder) == original, 'input drift')
    return output


def _measure(folder, separate=False):
    seal = packet(folder)
    case = read(folder/'case.json')
    exe, vvp = shutil.which('iverilog'), shutil.which('vvp')
    require(exe and vvp, 'missing Icarus')
    base = Path(exe).resolve().parent.parent
    require(Path(vvp).resolve().parent == base/'bin', 'Icarus paths differ')
    mounts = {'/input/'+n: folder/n for n in [*sources(case), BENCH]}
    if not base.is_relative_to('/usr'):
        require(base != Path('/') and (base/'lib/ivl').is_dir(), 'dedicated Icarus prefix required')
        for n in ('bin/iverilog', 'bin/vvp', 'lib/ivl'):
            mounts[str(base/n)] = base/n
    files = ['/input/'+n for n in [*case['files'], BENCH]]
    command = sandbox(mounts) + ['--symlink', 'usr/bin', '/bin', '--chdir', '/tmp',
        '--setenv', 'PATH', str(base/'bin')+':/usr/bin', '--', sys.executable, '-I', '-B',
        '-c', _WORKER, 'descriptor' if separate else 'stdout', *files]
    result = subprocess.run(command, check=True, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=30, env={'PATH': '/usr/bin', 'LANG': 'C.UTF-8'})
    require(packet(folder) == seal, 'input drift')
    return parse(result.stdout.decode(), len(case['expected']))
