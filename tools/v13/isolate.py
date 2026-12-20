"""Seal inputs before offline prediction, then verify both isolated replays."""
from importlib.metadata import version
import json
from pathlib import Path
import re
import subprocess
import sys

import pyslang

from runtime.phase16 import digest
from tools.v12.offline import write
from tools.v12.transfer.experiment import ROOT, HELPERS, PACKAGE, WORKER


ORDERS = ('forward', 'reverse')
REQUIRED = {'config.json', 'failure.log', 'source/unit.sv'}
OPTIONAL = {'source/monitor.sv', 'trace.vcd', 'design_spec.md'}
# Explicitly include lazy imports. Never mount source directories containing
# arbitrary untracked scripts, generated files, oracle data or Python caches.
MODULES = {
    'runtime': '__init__ campaign_evaluator diagnosis hardware_debug phase16 phase16f phase16q phase9_offline profiling telemetry',
    'runtime/evidence': '__init__ checker_trace context_budget event_extractor evidence_packet evidence_store excerpt_resolver failure_signature log_compactor log_parser selection_modes transaction_trace',
    'runtime/hardware': '__init__ compile_manifest graph_cache graph_store hierarchy rtl_ast signal_dependency symbol_index',
    'runtime/localization': '__init__ advanced_ranking contrast_ranking evidence_guided fault_seeds obligation_trace ranking_forensics suspicious_rtl temporal_slice transaction_contrast',
    'runtime/v12': '__init__ pool session static_localization',
    'runtime/waveform': '__init__ anomaly clock_mapper observability protocol_checker vcd_reader waveform_index',
    'tools/v12': '__init__ offline phase23 contracts witness',
    'tools/v13': '__init__ model worker monitor structure drivers independent',
}


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _code(stage):
    _require(stage in ('1', '2', '3', '4', '5'), 'unknown stage')
    paths = [*HELPERS, Path('configs/v1.2/protocol.json')]
    paths.extend(PACKAGE / (s + '.py') for s in WORKER)
    paths.extend(Path(folder) / (s + '.py') for folder, names in MODULES.items()
                 for s in names.split())
    if stage == '5':
        paths.append(Path('tools/v13/portfolio.py'))
    return paths


def _mapping(path):
    def unique(items):
        result = dict(items)
        _require(len(result) == len(items), 'duplicate key')
        return result

    _require(path.is_file() and not path.is_symlink(), 'expected regular manifest')
    data = json.loads(path.read_text(), object_pairs_hook=unique)
    _require(isinstance(data, dict) and data, 'empty or malformed manifest')
    return data


def _directory(path, expected):
    _require(path.is_dir() and not path.is_symlink(), 'invalid directory')
    _require({p.name for p in path.iterdir()} == expected, 'unexpected or missing entries')
    for p in path.iterdir():
        _require(not p.is_symlink() and (p.is_file() or p.is_dir()), 'unsafe entry')


def _public(root):
    _require(root.is_dir() and not root.is_symlink(), 'invalid public directory')
    names = _mapping(root / 'public.json')
    _directory(root, set(names) | {'public.json'})
    for name, sha in names.items():
        _require(re.fullmatch('[0-9a-f]{24}', name), 'invalid packet id')
        folder = root / name
        challenge = folder / 'challenge.json'
        manifest = _mapping(challenge)
        _require(digest(challenge) == sha, 'changed packet seal')
        files = manifest.get('inputs')
        _require(isinstance(files, dict) and REQUIRED <= files.keys() <= REQUIRED | OPTIONAL,
                 'unexpected packet inputs')
        paths = [Path(p) for p in files]
        _directory(folder, {'challenge.json'} | {p.parts[0] for p in paths})
        _directory(folder / 'source', {p.name for p in paths if len(p.parts) == 2})
        for p, fingerprint in files.items():
            _require((folder / p).is_file() and digest(folder / p) == fingerprint, 'changed input')
    return names


def _snapshot(run, stage):
    paths = _code(stage)
    policies = ['dev_protocol', 'challenge', 'drivers']
    if stage == '5':
        policies.append('closure')
    host = [Path('tools/v13/isolate.py'), Path('tools/v12/transfer/experiment.py')]
    host.extend(Path('configs/v1.3') / (name + '.json') for name in policies)
    for p in paths + host:
        _require((ROOT / p).resolve() == ROOT / p and (ROOT / p).is_file(), 'unsafe dependency')
    names = _public(run / 'public')
    _require(_mapping(run / 'truth.json').keys() == names.keys(), 'unpaired truth')
    return dict(stage=stage, public=digest(run / 'public/public.json'), truth=digest(run / 'truth.json'),
                code={str(p): digest(ROOT / p) for p in paths},
                coordinator={str(p): digest(ROOT / p) for p in host},
                python=sys.version, pyslang=version('pyslang'), pyvcd=version('pyvcd'))


def _receipt(run, expected):
    preflight = run / 'preflight.json'
    _require(_mapping(preflight) == expected == _snapshot(run, expected['stage']), 'preflight drift')
    names = _mapping(run / 'public/public.json')
    hashes, perf = set(), {}
    for order in ORDERS:
        dest = run / order
        _directory(dest, {'freeze.json', 'perf.json'} | {n + '.json' for n in names})
        freeze = _mapping(dest / 'freeze.json')
        _require(freeze.keys() == names.keys() == _mapping(dest / 'perf.json').keys(), 'replay scope')
        for name, sha in freeze.items():
            _require(digest(dest / (name + '.json')) == sha, 'changed prediction')
        hashes.add(digest(dest / 'freeze.json'))
        perf[order] = digest(dest / 'perf.json')
    _require(len(hashes) == 1, 'replay drift')
    return dict(**expected, preflight=digest(preflight), predictions=hashes.pop(), perf=perf)


def verify(run, stage=None):
    """Recheck code, protocols, inputs and every output before a trusted join."""
    run = Path(run)
    preflight = _mapping(run / 'preflight.json')
    _require(stage is None or stage == preflight.get('stage'), 'stage mismatch')
    receipt = _mapping(run / 'seal.json')
    _require(receipt == _receipt(run, preflight), 'receipt mismatch')
    return receipt


def execute(run, stage):
    run = Path(run).resolve()
    expected = _snapshot(run, stage)
    venv, deps = Path(sys.prefix).resolve(), Path(pyslang.__file__).resolve().parents[1]
    _require(venv != Path('/usr'), 'use an isolated Python environment')
    for path in (venv, deps, Path('/usr'), Path('/lib64').resolve()):
        _require(path != Path('/') and not run.is_relative_to(path) and not ROOT.is_relative_to(path),
                 'use an isolated Python environment')
    cmd = ['bwrap', '--unshare-all', '--die-with-parent', '--ro-bind', '/usr', '/usr',
           '--ro-bind', '/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp',
           '--setenv', 'HOME', '/tmp', '--setenv', 'PATH', '/usr/bin',
           '--setenv', 'PYTHONPATH', str(deps), '--setenv', 'PYTHONDONTWRITEBYTECODE', '1']
    for path in (venv, deps):
        cmd.extend(['--ro-bind', str(path), str(path)])
    for p in expected['code']:
        cmd.extend(['--ro-bind', str(ROOT / p), '/code/' + p])
    cmd.extend(['--ro-bind', str(run / 'public'), '/packets', '--chdir', '/code'])
    write(run / 'preflight.json', expected)
    for order in ORDERS:
        dest = run / order
        dest.mkdir(mode=0o700)
        subprocess.run(cmd + ['--bind', str(dest), '/output', '--', sys.executable,
                              '-m', 'tools.v13.worker', stage, order],
                       env={'PATH': '/usr/bin', 'LANG': 'C.UTF-8'}, check=True)
        _require(expected == _snapshot(run, stage), 'input or code changed during replay')
    write(run / 'seal.json', _receipt(run, expected))


if __name__ == '__main__':
    execute(Path(sys.argv[1]), sys.argv[2])
