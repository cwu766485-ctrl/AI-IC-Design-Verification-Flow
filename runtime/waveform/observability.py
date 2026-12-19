"""Plan contract signal projection and distinguish absent from checked evidence."""
import re
from types import SimpleNamespace

from runtime.waveform.anomaly import check_contract, known
from runtime.waveform.protocol_checker import analyze

SIGNAL_FIELDS = {
    'signal','enable','source','reset','request','done','valid','ready',
    'input_valid','output_valid','push','pop','full','empty','read_address',
    'write_address','read_data','write_data','read_enable','write_enable',
}
LIST_FIELDS = {'payload','enables','signals'}
DOMAIN_FIELDS = {'domain','read_domain','write_domain'}


def wave_name(name, aliases):
    if name in aliases:
        return aliases[name]
    match=re.fullmatch(r'(.+?)(\[-?\d+(?::-?\d+)?\])',name)
    return aliases.get(match[1],match[1])+match[2] if match else name


def normalize_contract(contract, aliases):
    result=dict(contract)
    for field in SIGNAL_FIELDS:
        if isinstance(result.get(field),str):
            result[field]=wave_name(result[field],aliases)
    for field in LIST_FIELDS:
        if isinstance(result.get(field),list):
            result[field]=[wave_name(name,aliases) for name in result[field]]
    if 'transition' in result:
        result['transition']=normalize_contract(result['transition'],aliases)
    return result


def requirements(contract):
    signals={contract[field] for field in SIGNAL_FIELDS if isinstance(contract.get(field),str)}
    for field in LIST_FIELDS:
        signals.update(contract.get(field,[]))
    domains={contract[field] for field in DOMAIN_FIELDS if isinstance(contract.get(field),str)}
    if 'transition' in contract:
        a,b=requirements(contract['transition']); signals.update(a);domains.update(b)
    return signals,domains


def projection_requirements(config):
    waveform=config.get('waveform') or {}; aliases=config.get('aliases',{})
    domains={name:{**row,'signal':wave_name(row['signal'],aliases)} for name,row in waveform.get('domains',{}).items()}
    protocols=[normalize_contract(row,aliases) for row in waveform.get('contracts',[])]
    anomalies=[normalize_contract(row,aliases) for row in config.get('anomaly_contracts',[])]
    required={row['signal'] for row in domains.values()}
    for row in protocols+anomalies:
        signals,_=requirements(row);required.update(signals)
    comparison=config.get('passing_waveform') or {}
    required.update(wave_name(name,aliases) for name in comparison.get('signals',[]))
    return sorted(required),domains,protocols,anomalies


def captured(wave,name):
    try:wave._access(name);return True
    except KeyError:return False


def protocol_checks(wave, clocks, contract, cutoff):
    """Count exercised public obligations from the same captured sample stream."""
    kind=contract['kind']
    edges={name:[t for t in times if cutoff is None or t<=cutoff] for name,times in clocks.edges.items()}
    prefix=SimpleNamespace(edges=edges,cycle=clocks.cycle)
    events=analyze(wave,prefix,[contract])
    def sample(signal,time):return wave.value(signal,time,before=True)
    def reset_known(time):
        if not contract.get('reset'):return True
        return sample(contract['reset'],time)==('1' if contract.get('reset_active','0')=='0' else '0')
    count=0
    if kind=='handshake':
        # Stability is exercised only by a stalled beat followed by a known sample.
        prior=False
        for time in edges[contract['domain']]:
            valid=sample(contract['valid'],time);ready=sample(contract['ready'],time)
            valid_sample=reset_known(time) and known(valid) and known(ready) and (valid!='1' or all(known(sample(name,time)) for name in contract.get('payload',[])))
            if prior and valid_sample:count+=1
            prior=valid_sample and valid=='1' and ready=='0'
    elif kind=='pipeline':
        # The existing checker emits only non-idle valid and mismatch rows.
        lat=contract['latency'];times=edges[contract['domain']]
        for index in range(lat,len(times)):
            if all(reset_known(t) for t in times[index-lat:index+1]) and all(sample(name,t)=='1' for name in contract.get('enables',[]) for t in times[index-lat:index+1]) and known(sample(contract['input_valid'],times[index-lat])) and known(sample(contract['output_valid'],times[index])):count+=1
    elif kind=='fifo':
        for action,flag,domain in [('push','full','write_domain'),('pop','empty','read_domain')]:
            count+=sum(sample(contract[action],time)=='1' and known(sample(contract[flag],time)) for time in edges[contract[domain]])
    return events,count


def inspect_contracts(wave,clocks,protocols,anomalies,cutoff):
    reports=[]; violations=[]; full_protocol=[]
    if not protocols and not anomalies:
        return [{'status':'NO_CONTRACT'}],[],[]
    for category,contracts in [('protocol',protocols),('anomaly',anomalies)]:
        for index,contract in enumerate(contracts):
            signals,domains=requirements(contract)
            row={'category':category,'index':index,'kind':contract['kind'],'required_signals':sorted(signals),'domains':sorted(domains),'valid_checks':0}
            if wave is None:
                row['status']='NO_WAVEFORM'
            elif missing:=sorted(name for name in signals if not captured(wave,name)):
                row.update(status='MISSING_SIGNAL',missing_signals=missing)
            elif any(domain not in clocks.edges or domain in getattr(clocks,'missing',set()) or
                     not clocks.edges[domain] or any(cutoff is None or t<=cutoff for t in clocks.uncertain[domain]) for domain in domains):
                row['status']='UNKNOWN_CLOCK'
            else:
                if category=='protocol':
                    events,checks=protocol_checks(wave,clocks,contract,cutoff)
                    full_protocol.extend(analyze(wave,clocks,[contract]))
                else:
                    diagnostic={};events=check_contract(wave,clocks,contract,diagnostics=diagnostic,until_fs=cutoff)
                    checks=diagnostic.get('valid_checks',0)
                found=[e for e in events if 'VIOLATION' in e['type'] and (cutoff is None or e['time_fs']<=cutoff)]
                row.update(status='VIOLATION' if found else 'PASS' if checks else 'NO_VALID_SAMPLE',valid_checks=checks,violation_count=len(found))
                violations.extend({**event,'contract_category':category,'contract_index':index} for event in found)
            reports.append(row)
    return reports, sorted(violations,key=lambda row:(row['time_fs'],row['type'])),sorted(full_protocol,key=lambda row:(row['time_fs'],row['type']))


def sample_audit(wave, clocks, protocols, anomalies, cutoff):
    """Per-domain counts of observable, reset, unknown and trigger samples."""
    from collections import Counter
    results = []
    for category, contracts in (("protocol", protocols), ("anomaly", anomalies)):
        for index, contract in enumerate(contracts):
            signals, domains = requirements(contract)
            for domain in sorted(domains):
                counts = Counter()
                if wave is None:
                    results.append({"category":category,"index":index,"domain":domain,"status":"NO_WAVEFORM"})
                    continue
                times = clocks.edges.get(domain, [])
                missing = sorted(name for name in signals if not captured(wave,name))
                for time in times:
                    if cutoff is not None and time > cutoff:
                        counts["after_failure"] += 1
                        continue
                    if missing:
                        counts["missing_signal"] += 1
                        continue
                    values = {name:wave.value(name,time,before=True) for name in signals}
                    if any(not known(value) for value in values.values()):
                        counts["unknown_value"] += 1
                        continue
                    if contract.get("reset") and values[contract["reset"]] == contract.get("reset_active","0"):
                        counts["reset"] += 1
                        continue
                    counts["known_nonreset"] += 1
                    if contract["kind"]=="handshake":
                        counts["stall" if values[contract["valid"]]=="1" and values[contract["ready"]]=="0"
                               else "transfer" if values[contract["valid"]]=="1" else "no_trigger"] += 1
                results.append({"category":category,"index":index,"kind":contract["kind"],"domain":domain,
                                "edges":len(times),"uncertain_edges":len(clocks.uncertain.get(domain,[])),
                                "counts":dict(counts),"missing_count":len(missing)})
    return results
