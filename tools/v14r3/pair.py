"""Post-study two-step public verification. One observation, one candidate, no search."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

from tools.v14.isolate import sandbox
from tools.v14r3.agent import POLICY, digest, encoded, packet, read, require, save
from tools.v14r3.engine import check_case, effects, parse


def measure(folder, source, size):
    """One immutable source and one bench. Keep raw checkpoints private."""
    exe = shutil.which('iverilog')
    runtime = shutil.which('vvp')
    require(exe and runtime, 'missing Icarus')
    base = Path(exe).resolve().parent.parent
    require(Path(runtime).resolve().parent == base/'bin', 'Icarus paths differ')
    mounts = {'/unit.sv': folder/source, '/bench.sv': folder/'bench.sv'}
    if not base.is_relative_to('/usr'):
        require(base != Path('/') and (base/'lib/ivl').is_dir(), 'dedicated Icarus prefix required')
        for name in ('bin/iverilog','bin/vvp','lib/ivl'):
            mounts[str(base/name)] = base/name
    command = sandbox(mounts) + ['--symlink','usr/bin','/bin','--chdir','/tmp',
        '--setenv','PATH',str(base/'bin')+':/usr/bin','--',sys.executable,'-I','-B','-c',
        """import resource, subprocess, sys
resource.setrlimit(resource.RLIMIT_FSIZE, (8388608, 8388608))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
t = int(sys.argv[1])
subprocess.run(['iverilog','-g2012','-s','tb','-o','sim','/unit.sv','/bench.sv'],
               check=True, timeout=t, stdout=subprocess.DEVNULL)
with open('raw', 'wb') as f:
    subprocess.run(['vvp','-N','sim'], check=True, timeout=t, stdout=f)
with open('raw', 'rb') as f:
    sys.stdout.buffer.write(f.read())
""", str(read(POLICY)['limits']['timeout'])]
    result = subprocess.run(command, check=True, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=15, env={'PATH':'/usr/bin','LANG':'C.UTF-8'})
    return parse(result.stdout.decode(), size)


def compare(expected, before, after):
    delta = effects(expected, before, after)
    failures = sum(b != e for e,b in zip(expected,before,strict=True))
    require(failures > 0, 'no baseline failure')
    status = ('REGRESSION' if delta['regressed'] else
              'PUBLIC_PASS' if delta['recovered'] == failures else 'INCOMPLETE')
    report = dict(status=status, failed_before=failures, **delta)
    for i,(e,b,a) in enumerate(zip(expected,before,after,strict=True)):
        if a != e:
            report.setdefault('first_regression' if b == e else 'first_remaining',
                              dict(checkpoint=i, expected=e, before=b, after=a))
    return report


def begin(folder, session):
    seal = packet(folder, 'observe')
    require(not session.resolve().is_relative_to(folder.resolve()), 'session inside packet')
    case = read(folder/'case.json')
    limits = read(POLICY)['limits']
    check_case(case, limits)
    session.mkdir(mode=0o700, parents=True)
    expected = case['expected']
    before, width = measure(folder, 'unit.sv', len(expected))
    require(seal == packet(folder,'observe'), 'packet changed')
    require(max(expected).bit_length() <= width, 'expected value out of range')
    bad = [i for i,(b,e) in enumerate(zip(before,expected,strict=True)) if b != e]
    baseline = session/'baseline.json'
    save(baseline, dict(inputs=seal, values=before, width=width, policy=digest(POLICY)))
    report = dict(status='REPRODUCED' if bad else 'NO_FAILURE', attempts=1,
                  seal=digest(baseline), failed=len(bad), passed=len(expected)-len(bad))
    if bad:
        i = bad[0]
        report['first_mismatch'] = dict(checkpoint=i, expected=expected[i], observed=before[i])
    save(session/'begin.json', report)
    return report


def finish(folder, session, anchor):
    baseline = session/'baseline.json'
    require(not session.is_symlink() and not baseline.is_symlink() and digest(baseline) == anchor,
            'invalid baseline seal')
    state = read(baseline)
    full = packet(folder, 'review')
    require(state['inputs'] == {k:v for k,v in full.items() if k != 'candidate.sv'} and
            state['policy'] == digest(POLICY), 'verification inputs changed')
    expected = read(folder/'case.json')['expected']
    require(state['values'] != expected, 'no failure')
    # Reserve before execution. A failed compile also spends the final attempt.
    save(session/'attempt.json', dict(baseline=anchor, inputs=full))
    after, width = measure(folder, 'candidate.sv', len(expected))
    require(width == state['width'] and packet(folder,'review') == full, 'observation drift')
    report = dict(compare(expected, state['values'], after), attempts=2, seal=anchor,
                  kind='PUBLIC_CHECKS_ONLY', candidate_sha256=full['candidate.sv'])
    save(session/'after.json', dict(values=after, width=width))
    save(session/'finish.json', report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['begin','finish'])
    parser.add_argument('--input',type=Path,required=True,help='trusted public packet')
    parser.add_argument('--session',type=Path,required=True)
    parser.add_argument('--seal',help='baseline digest returned by begin')
    args = parser.parse_args(argv)
    try:
        result = (begin(args.input, args.session) if args.action == 'begin'
                  else finish(args.input, args.session, args.seal))
    except (ValueError, OSError, subprocess.SubprocessError, TypeError, KeyError) as error:
        print(encoded(dict(status='BLOCKED',reason=type(error).__name__)).decode(), file=sys.stderr)
        return 2
    print(encoded(result).decode())
    return int(result['status'] not in ('REPRODUCED','PUBLIC_PASS'))


if __name__ == '__main__':
    sys.exit(main())
