"""Trusted generation only. Read two pinned open-source blobs, never a user's working files."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import os
import random
import re
import subprocess

from pyslang import syntax

from runtime.waveform.vcd_reader import read_vcd
from tools.v12.transfer.simulate import run_sv

CONFIG = Path(__file__).resolve().parents[2] / 'configs/v1.4/r2/public_ip.json'
PLAN = json.loads(CONFIG.read_text())
PORTS = {
    'arbiter': (('req_i', 'update_i', 'grant_i'), (4, 1, 1), 'grant_o'),
    'credit': (('credit_valid_i', 'credit_id_i', 'consume_credit_valid_i', 'consume_credit_id_i'),
               (1, 2, 1, 2), 'vc_not_full_o'),
}


def _require(ok, why):
    if not ok:
        raise ValueError(why)


def _sha(raw):
    return sha256(raw).hexdigest()


def _save(path, value):
    with path.open('x') as f:
        json.dump(value, f, sort_keys=True, separators=(',', ':'))


def _read(path):
    return json.loads(path.read_text())


def _upstream():
    repo = Path(os.environ.get('FLOONOC_ROOT', Path.home() / 'workspace/FlooNoC')).resolve()
    def git(*args):
        return subprocess.check_output(['git', '--no-replace-objects', '-C', str(repo), *args],
                                       stderr=subprocess.PIPE, timeout=15)
    _require(git('remote','get-url','origin').decode().strip() == PLAN['source'], 'unverified public origin')
    def blob(name, expected):
        raw = git('cat-file','blob',PLAN['commit']+':'+name)
        _require(_sha(raw)==expected, 'wrong upstream blob')
        return raw.decode('ascii')
    blob('LICENSE-SHL', PLAN['license_sha256'])
    result = {}
    for kind, spec in PLAN['modules'].items():
        rtl = blob(spec['path'], spec['sha256'])
        _require('SPDX-License-Identifier: '+PLAN['license'] in rtl, 'missing notice')
        result[kind] = rtl
    return result


def _adapt(text, kind):
    lines = text.splitlines()
    # Keep license and line numbering. The generated private copy records the adaptation.
    lines[3] = '// Modified for local R2 tests. Parameters fixed, dependencies inlined.'
    for i in range(4,len(lines)):
        lines[i] = lines[i].split('//')[0].rstrip()
    text = '\n'.join(lines)+'\n'
    text = text.replace('`include "common_cells/registers.svh"', '')
    text = text.replace('cf_math_pkg::idx_width', '$clog2')
    if kind=='arbiter':
        text = text.replace('NumInputs = 2,','NumInputs = 4,')
    else:
        text = re.sub(r"(NumVC\s*=\s*)32'd5,",r"\g<1>32'd4,",text)
        text = re.sub(r"(VCIdxWidthMax\s*=\s*)32'd0,",r"\g<1>32'd2,",text)
    def ff(m):
        q,d,rst = (x.strip() for x in m[1].split(','))
        return f'always_ff @(posedge clk_i or negedge rst_ni) if (!rst_ni) {q} <= {rst}; else {q} <= {d};'
    text,n = re.subn(r'`FF\(([^\n]+)\)',ff,text)
    _require(n==1 and '`' not in text, 'unexpected macro')
    return text


def _anonymous(text):
    tokens = []
    tree = syntax.SyntaxTree.fromText(text)
    _require(not len(tree.diagnostics),'unexpected RTL syntax')
    def visitor(node):
        if node.kind.name == 'Identifier':
            tokens.append((node.location.offset, node.rawText))
    tree.root.visit(visitor)
    mapping = {s:'w'+_sha((str(PLAN['seed'])+'/'+s).encode())[:16] for _,s in tokens}
    _require(len(set(mapping.values()))==len(mapping), 'name collision')
    for pos, old in reversed(tokens):
        text = text[:pos]+mapping[old]+text[pos+len(old):]
    return text,mapping


def _render(source, kind, variant, site=None):
    src = _adapt(source,kind)
    if site:
        target,a,b = site
        lines = src.splitlines()
        _require(lines[target-1].count(a)==1, 'unexpected mutation token')
        lines[target-1] = lines[target-1].replace(a,b)
        src = '\n'.join(lines)+'\n'
    top = re.search(r'\bmodule\s+(\w+)',src)[1]
    mapping = {}
    if variant=='renamed':
        src,mapping = _anonymous(src)
    return src,mapping.get(top,top),mapping


def _transactions(kind):
    """Return independent pre-edge expected port values and legal input scenarios."""
    rng = random.Random(PLAN['seed'])
    scenarios = []
    for i in range(6+PLAN['random_scenarios']):
        state, available, values = 0,[2]*4,[]
        for j in range(PLAN['cycles']):
            if kind=='arbiter':
                mask = (0 if i==0 else 1<<(i-1) if i<5 else 15 if i==5 else rng.randrange(16))
                grant = int(bool(mask) and (i<=5 or rng.randrange(2)))
                update = int(grant and (i<=5 or rng.randrange(2)))
                pins = (mask,update,grant)
                chosen = next(((state+k)%4 for k in range(4) if mask & (1<<((state+k)%4))),None)
                out = 0 if chosen is None else 1<<chosen
                if grant:
                    state = (chosen+update)%4
            else:
                out = sum((n>0)<<lane for lane,n in enumerate(available))
                if i==0:
                    take = put = None
                elif i<5:
                    take = i-1 if j in (0,1,4,6) else None
                    put = i-1 if j in (2,3,6,7) else None
                elif i==5:
                    take = j%4
                    put = (j-1)%4 if j else None
                else:
                    take = rng.choice([None]+[lane for lane,n in enumerate(available) if n>0])
                    put = rng.choice([None]+[lane for lane,n in enumerate(available) if n<2])
                pins = (int(put is not None),put or 0,int(take is not None),take or 0)
                _require((take is None or available[take]>0) and
                         (put is None or available[put]<2), 'credit applied outside legal range')
                if take is not None:
                    available[take] -= 1
                if put is not None:
                    available[put] += 1
                _require(all(0<=v<=2 for v in available), 'illegal credit request')
            values.append((pins,out))
        scenarios.append(values)
    return scenarios


def _bench(kind,top,mapping):
    inputs,widths,output = PORTS[kind]
    def alias(n):
        return mapping.get(n,n)
    connections = [(alias(n),var) for n,var in [('clk_i','clk'),('rst_ni','rst_n'),(output,'observed')]]
    connections.extend((alias(n),f'a{k}') for k,n in enumerate(inputs))
    header = ['`timescale 1ns/1ns','module tb;', 'reg clk=0, rst_n=1;', 'wire [3:0] observed;']
    header.extend(f'reg [{w-1}:0] a{k}=0;' for k,w in enumerate(widths))
    header += [top+' dut('+','.join(f'.{port}({wire})' for port,wire in connections)+');',
               'initial begin', '$dumpfile("wave.vcd"); $dumpvars(0,dut);']
    for scenario in _transactions(kind):
        header.append('rst_n=0; #5 clk=1; #5 clk=0; rst_n=1;')
        for pins,_ in scenario:
            header.append(' '.join(f'a{k}={value};' for k,value in enumerate(pins))+
                          ' #5 $display("OBS %0d %b",$time,observed); clk=1; #5 clk=0;')
    return '\n'.join(header+['$finish;','end','endmodule',''])


def _samples(stdout,kind):
    rows = [s.split() for s in stdout.splitlines() if s.startswith('OBS ')]
    expected = _transactions(kind)
    _require(len(rows)==sum(map(len,expected)), 'missing observation')
    ptr, scenarios, clock = 0,[],0
    for sequence in expected:
        samples, first = [],None
        clock += 10
        for _,value in sequence:
            tag,t,bits = rows[ptr]
            ptr += 1
            _require(int(t)==clock+5 and re.fullmatch('[01]{4}',bits), 'unknown or mistimed observation')
            clock += 10
            if first is None:
                samples.append(int(t))
                if int(bits,2)!=value:
                    first = int(bits,2)^value
        scenarios.append(dict(samples=samples,failed=bool(first),
                              mismatch_bits=[i for i in range(4) if (first or 0)&(1<<i)]))
    return scenarios


def _normalized_wave(path):
    return re.sub(rb'\A\$date\s+.*?\$end', b'$date simulation $end',
                  path.read_bytes(), count=1, flags=re.S)


def _reconstruct(folder,kind,variant,site,source):
    dut,top,aliases = _render(source,kind,variant,site)
    clean,orig,ref_aliases = _render(source,kind,variant)
    _require((top,aliases)==(orig,ref_aliases), 'different interface')
    changed = [i for i,(a,b) in enumerate(zip(dut.splitlines(), clean.splitlines(),strict=True),1) if a!=b]
    _require(changed==[site[0]], 'not a one-line intervention')
    bench = _bench(kind,top,aliases)
    port = PORTS[kind][-1]
    observe = aliases.get(port,port)
    views,signature = {},{}
    for arm,rtl in [('clean',clean),('mutant',dut)]:
        run = folder/arm
        _require((run/'design.sv').read_text()==rtl and (run/'bench.sv').read_text()==bench,
                 'changed stimulus or design')
        output = (run/'simulate.stdout').read_text()
        views[arm] = _samples(output,kind)
        wave = read_vcd(run/'wave.vcd')
        _require(wave.timescale_fs==10**6 and all(n.startswith('tb.dut.') for n in wave.signals),
                 'wrong time unit or extra scope')
        for row in output.splitlines():
            if row.startswith('OBS '):
                _,tick,bits = row.split()
                actual = wave.value('tb.dut.'+observe,int(tick)*wave.timescale_fs,before=True)
                _require(actual==bits, 'pre-edge value is inconsistent')
        signature[arm] = _sha(output.encode())
    _require(not any(s['failed'] for s in views['clean']), 'clean disagrees with independent contract')
    return (dict(top=top,scope='tb.dut',observe=observe,scenarios=views['mutant']),
            dut,_normalized_wave(folder/'mutant/wave.vcd'),signature)


def _cases():
    for kind,spec in PLAN['modules'].items():
        for i,site in enumerate(spec['sites']):
            for v in PLAN['variants']:
                key = _sha(f"{PLAN['seed']}|public_ip|{kind}|{i}|{v}".encode())[:24]
                yield key,kind,site,v,dict(family=kind,pair=f'{kind}-{i}',variant=v,target=site[0])


def _status(case):
    failures = [s['failed'] for s in case['scenarios']]
    return 'ALL_FAIL' if all(failures) else 'MIXED' if any(failures) else 'UNDETECTED'


def _registration():
    return dict(protocol_sha256=_sha(CONFIG.read_bytes()),generator_sha256=_sha(Path(__file__).read_bytes()),
                schedule=[key for key,*_ in _cases()])


def generate(out):
    """Seal every scheduled attempt, including invalid and non-detected variants."""
    out = Path(out)
    out.mkdir(mode=0o700,parents=True)
    _save(out/'registration.json', _registration())
    sources = _upstream()
    truth = {}
    for key,kind,site,v,record in _cases():
        folder = out/'oracle'/key
        record['runs'] = {}
        try:
            for arm,location in [('clean',None),('mutant',site)]:
                text,top,aliases = _render(sources[kind],kind,v,location)
                result = run_sv(text,_bench(kind,top,aliases),folder/arm)
                record['runs'][arm] = {k:result[k] for k in ('ok','error','version')}
            _require(all(r['ok'] for r in record['runs'].values()), 'simulation failed')
            case,dut,trace,sig = _reconstruct(folder,kind,v,site,sources[kind])
            packet = out/'public'/key
            packet.mkdir(mode=0o700,parents=True)
            (packet/'unit.sv').write_text(dut)
            (packet/'trace.vcd').write_bytes(trace)
            _save(packet/'case.json',case)
            record.update(status=_status(case),signature=sig,failed=[s['failed'] for s in case['scenarios']])
        except (ValueError,OSError) as error:
            record.update(status='INVALID',reason=str(error))
        truth[key] = record
    _save(out/'truth.json',truth)
    return truth


def verify(out):
    """Reconstruct upstream source, perturbation, legal observations and each public packet."""
    out = Path(out)
    _require(_read(out/'registration.json')==_registration(), 'manifest drift')
    sources,truth = _upstream(),_read(out/'truth.json')
    _require(set(truth)=={k for k,*_ in _cases()}, 'wrong denominator')
    statuses = Counter()
    expected, paired = set(),{}
    runs,checks = 0,0
    for key,kind,site,v,meta in _cases():
        row = truth[key]
        _require(all(row[k]==value for k,value in meta.items()),'incorrect identity')
        statuses[row['status']] += 1
        runs += len(row['runs'])
        if row['status']=='INVALID':
            _require(not (out/'public'/key).exists() and row['reason'], 'invalid published packet')
            continue
        expected.add(key)
        _require(set(row['runs'])=={'mutant','clean'} and all(r['ok'] for r in row['runs'].values()),
                 'incomplete run')
        case,dut,trace,sig = _reconstruct(out/'oracle'/key,kind,v,site,sources[kind])
        _require(sig==row['signature'] and sig==paired.setdefault(row['pair'],sig),'rename mismatch')
        checks += 2*sum(map(len,_transactions(kind)))
        packet = out/'public'/key
        _require({p.name for p in packet.iterdir()}=={'unit.sv','trace.vcd','case.json'} and
                 _read(packet/'case.json')==case and (packet/'unit.sv').read_text()==dut and
                 (packet/'trace.vcd').read_bytes()==trace and _status(case)==row['status'] and
                 [s['failed'] for s in case['scenarios']]==row['failed'], 'public packet drift')
    _require({p.name for p in (out/'public').iterdir()}==expected, 'additional packets')
    return dict(scope='artificial mutations in adapted public RTL modules', upstream='pulp-platform/FlooNoC',
                commit=PLAN['commit'],license=PLAN['license'],source_groups=1,modules=len(sources),
                sites=len(truth)//len(PLAN['variants']),packets=len(expected),status=dict(statuses),
                simulations=runs,pre_edge_checks=checks,scenarios_per_input=len(_transactions('credit')),
                sha256=_sha((out/'registration.json').read_bytes()),
                source_sha256={k:_sha(v.encode()) for k,v in sources.items()})
