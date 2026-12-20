"""Observation-only utility. No source ranking, training, or external comparison."""
from collections import Counter
from statistics import median

from runtime.waveform.vcd_reader import read_vcd
from tools.v14r2.isolation import POLICY, inputs, read
from tools.v14r2.spectrum import encoded, known, require, validate


def witness(folder):
    """Cite first failing / passing endpoints from the provided independent windows."""
    limits = read(POLICY)['limits']
    seal = inputs(folder)
    case = read(folder/'case.json')
    validate(case, limits)
    trace = folder/'trace.vcd'
    require('trace.vcd' in seal and trace.stat().st_size <= limits['wave_bytes'], 'wave missing or large')
    name = case['scope']+'.'+case['observe']
    wave = read_vcd(trace, signals=[name])
    require(name in wave.signals and wave.sha256 == seal['trace.vcd'], 'wave changed or unbound')
    rows = case['scenarios']
    failed = sum(r['failed'] for r in rows)
    report = dict(kind='ENDPOINT_OBSERVATIONS', checker_outcomes='SUPPLIED', signal=name,
                  tick_fs=wave.timescale_fs, sample='strictly_before', inputs=seal,
                  failed=failed, passed=len(rows)-failed, events=[])
    seen = set()
    for i, row in enumerate(rows):
        tick = row['samples'][-1]
        time = tick*wave.timescale_fs
        value = wave.value(name,time,before=True)
        lines = wave.citation(name,time,before=True)
        require(known(value) and lines and time <= wave.end_fs, 'unknown or missing endpoint')
        require(all(b<len(value) for b in row.get('mismatch_bits',())), 'bit outside output')
        if row['failed'] not in seen:
            event = dict(scenario=i, failed=row['failed'], tick=tick, actual=value, vcd_lines=list(lines))
            if 'mismatch_bits' in row:
                event['checker_mismatch_bits'] = row['mismatch_bits']
            report['events'].append(event)
            seen.add(row['failed'])
    require(inputs(folder)==seal, 'packet changed')
    require(len(encoded(report)) <= limits['compact_bytes'], 'summary too large')
    return report


def audit(public):
    """Post-study check on the sealed public inputs, independent of fault labels."""
    from tools.v14r2.witness_check import check
    totals = Counter()
    sizes, raw = [], []
    for folder in sorted(public.iterdir()):
        report = witness(folder)
        totals['checked_events'] += check(folder, report)
        totals['packets'] += 1
        totals['all_failed'] += int(report['passed']==0)
        totals['all_passed'] += int(report['failed']==0)
        sizes.append(len(encoded(report)))
        raw.append((folder/'trace.vcd').stat().st_size)
    return dict(totals, median_summary_bytes=median(sizes), max_summary_bytes=max(sizes),
                median_vcd_bytes=median(raw))
