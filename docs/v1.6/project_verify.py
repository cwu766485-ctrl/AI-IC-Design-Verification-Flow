"""Run with PYTHONPATH including the repository root. Only read public packets."""
from hashlib import sha256
import json
from pathlib import Path
import sys

from tools.v16.project import canonical, inspect_project, packet_config


def replay(root):
    checks, refusals = [], []
    for i in range(1, 7):
        packet = root/str(i)/'public'
        for bench in (False, True):
            cfg = packet_config(packet, bench)
            if bench:
                legacy = cfg.copy()
                legacy.pop('timescale')
                try:
                    inspect_project(packet, legacy)
                except ValueError as exc:
                    refusals.append(dict(packet=i, rejection=str(exc)))
            report = inspect_project(packet, cfg)
            checks.append(dict(packet=i, configuration='testbench' if bench else 'dut',
                               input_seal=report['seal'], top=cfg['top'], errors=report['errors'],
                               warnings=sum(report['diagnostics'].values()),
                               files=len(report['compile']['files']),
                               elaborated=len(report['instances']), scopes=len(report['generates']),
                               report_sha=sha256(canonical(report)).hexdigest()))
    return dict(slang=report['pyslang_version'], preflight_without_default_timescale=refusals,
                checks=checks)


if __name__ == '__main__':
    expected = json.loads(Path(__file__).with_name('project_replay.json').read_bytes())
    if replay(Path(sys.argv[1])) != expected:
        raise SystemExit('public packet elaboration changed')
    print('12/12 elaboration reports and timescale preflight match')
