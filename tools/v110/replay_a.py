"""Record supplemental simulator transcripts and qualified history A controls."""
import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

if __package__:
    from . import history_a as history
else:
    import history_a as history
from tools.v14r3.engine import parse
from tools.v14r5.packet import BENCH, _WORKER, packet, sandbox
from tools.v14r2.spectrum import require

DMA_DEBUG = re.compile(r'(?:READ|WRITE) TRANSACTION: ADDR: [0-9a-f]+  LEN: [0-9a-f]+ @ time +[0-9]+')


def capture(folder, raw):
    seal = packet(folder)
    case = history.read(folder / 'case.json')
    base = Path(shutil.which('iverilog')).resolve().parent.parent
    require(Path(shutil.which('vvp')).resolve().parent == base / 'bin', 'Icarus paths differ')
    mounts = {'/input/' + n: folder / n for n in [*history.sources(case), BENCH]}
    if not base.is_relative_to('/usr'):
        require(base != Path('/') and (base / 'lib/ivl').is_dir(), 'dedicated Icarus prefix required')
        for name in ('bin/iverilog', 'bin/vvp', 'lib/ivl'):
            mounts[str(base / name)] = base / name
    files = ['/input/' + n for n in [*case['files'], BENCH]]
    command = sandbox(mounts) + [
        '--symlink', 'usr/bin', '/bin', '--chdir', '/tmp',
        '--setenv', 'PATH', str(base / 'bin') + ':/usr/bin', '--', sys.executable,
        '-I', '-B', '-c', _WORKER, *files,
    ]
    result = subprocess.run(command, check=False, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=30, env={'PATH': '/usr/bin', 'LANG': 'C.UTF-8'})
    raw.write_bytes(result.stdout)
    raw.with_suffix('.stderr').write_bytes(result.stderr)
    result.check_returncode()
    require(packet(folder) == seal, 'input drift')
    transcript = result.stdout.decode()
    expected = case['expected']
    try:
        return parse(transcript, len(expected))
    except ValueError as error:
        raw.with_suffix('.preflight').write_text(str(error) + '\n')
        filtered = '\n'.join(line for line in transcript.splitlines() if not DMA_DEBUG.fullmatch(line.strip()))
        require(filtered.splitlines() != transcript.splitlines(), 'unexpected transcript')
        return parse(filtered, len(expected))


def run(data, destination):
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    results = {}
    for (key, row), build in zip(history.cohort().items(), history.BUILDERS, strict=True):
        root = data / key
        checks, controls = {}, {}
        passed = (root / 'precheck.json').exists()
        for n, split in enumerate(history.SPLITS):
            checks[split], controls[split] = {}, {}
            for side in ('original', 'fixed'):
                for mode, group in [('checks', checks), ('controls', controls)]:
                    try:
                        raw = destination / f'{key}_{split}_{side}_{mode}.stdout'
                        runner = history.measure if passed else lambda folder: capture(folder, raw)
                        group[split][side] = history.check_case_split(
                            root, row, build, n, side, control=mode == 'controls', runner=runner)
                    except (ValueError, subprocess.CalledProcessError) as error:
                        group[split][side] = {'error': str(error).splitlines()[0]}
        results[key] = dict(checks=checks, controls=controls, precheck=passed)
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('summary', type=Path)
    args = parser.parse_args()
    results = run(args.data, args.destination)
    history.save(args.summary, results)
    history.verify(results)
