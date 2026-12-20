"""Independent R2 confirmation fixtures, simulator, oracle and receipt verifier.

Never import this module into the predictor. The predictor receives a copy of
only the public DUT, the DUT-only fault waveform and per-scenario observations.
"""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import hashlib
import itertools
import json
from pathlib import Path
import re
import sys

from pyslang import syntax

from runtime.waveform.vcd_reader import read_vcd
from tools.v12.transfer.simulate import run_sv

CONFIG = Path(__file__).resolve().parents[2] / 'configs/v1.4/r2/panel.json'
PLAN = json.loads(CONFIG.read_text())
MARKER = re.compile(r'«([^¦»\n]+)¦([^«¦»\n]+)»')
SMOKE = dict(inputs=(1,4), output=4, observe='value', top='latch_cell',
             rtl="""module latch_cell(input clk, input rst, input load,
    input [3:0] d, output reg [3:0] value);
always @(posedge clk) begin
    if (rst) value <= 0;
    else if (load) value <= «d¦~d»;
end
endmodule
""", cases=[((0,1),0),((21,0),5),((3,),0),((16,22),6)])


def _ensure(ok, msg):
    if not ok:
        raise ValueError(msg)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest(path):
    return _sha(path.read_bytes())


def _read(path):
    return json.loads(path.read_bytes())


def _write(path, data):
    with path.open('x') as stream:
        print(json.dumps(data, indent=2, allow_nan=False, sort_keys=True), file=stream)


def _tokens(text):
    tree = syntax.SyntaxTree.fromText(text)
    _ensure(not tree.diagnostics, 'DUT or bench syntax error')
    symbols = []

    def visit(token):
        if token.kind.name == 'Identifier' and token.rawText != 'tb':
            symbols.append((token.location.offset, token.rawText))
    tree.root.visit(visit)
    return symbols


def _rename(text, aliases):
    for position, symbol in reversed(_tokens(text)):
        text = text[:position] + aliases[symbol] + text[position + len(symbol):]
    return text


def _bench(spec):
    """Stimulus and raw responses only. Expected values are never emitted in the HDL."""
    widths = spec['inputs']
    total = sum(widths)
    sequential = not spec.get('comb')
    pins = (['clk', 'rst'] if sequential else [])
    left = total
    for width in widths:
        left -= width
        pins.append(f'cmd[{left+width-1}:{left}]' if width>1 else f'cmd[{left}]')
    lines = ['`timescale 1ns/1ns','module tb;', 'reg clk=0, rst=0;',
             f'reg [{total-1}:0] cmd;', f'wire [{spec["output"]-1}:0] answer;',
             f'{spec["top"]} dut({", ".join(pins)}, answer);', 'initial begin',
             '$dumpfile("wave.vcd"); $dumpvars(0,dut);']
    tick = 0
    windows = []
    for ix,(actions,expected) in enumerate(spec['cases']):
        _ensure(actions and 0<=expected<2**spec['output'], 'invalid scenario')
        if sequential:
            lines.extend(['rst=1; cmd=0; #5; clk=1; #5; clk=0; rst=0;'])
            tick += 10
        samples = []
        for val in actions:
            _ensure(0<=val<2**total, 'input overflow')
            lines.append(f'cmd={total}\'d{val}; #5;')
            tick += 5
            samples.append(tick)
            if sequential:
                lines.append('clk=1; #5; clk=0;')
                tick += 5
        if sequential:
            # Observe the last state before an additional edge. This edge's
            # effects are discarded by the independent reset of the next test.
            lines.append('#5;')
            tick += 5
            samples.append(tick)
        lines.append(f'$display("OBS {ix} %0t %b", $time, answer);')
        lines.append('clk=1; #5; clk=0;' if sequential else '#5;')
        tick += 5
        windows.append(samples)
    lines.extend(['$finish;', 'end','endmodule'])
    return '\n'.join(lines)+'\n', windows


def _render(spec, site, anon):
    lines = spec['rtl'].splitlines()
    marks = [i for i,s in enumerate(lines) if MARKER.search(s)]
    _ensure(len(marks)==len(MARKER.findall(spec['rtl'])), 'multiple marks per line')
    loc = marks[site]
    corrected = [MARKER.sub(r'\1',s) for s in lines]
    fault = corrected.copy()
    fault[loc] = MARKER.sub(r'\2',lines[loc])
    dut,clean = ('\n'.join(body)+'\n' for body in (fault,corrected))
    bench, windows = _bench(spec)
    alias = {}
    if anon:
        names = {s for text in (dut,clean,bench) for _,s in _tokens(text)}
        alias = {s:'v'+_sha(f"{PLAN['seed']}|{spec['top']}|{s}".encode())[:18] for s in names}
        _ensure(len(names)==len(set(alias.values())), 'alias collision')
        dut,clean,bench = (_rename(text,alias) for text in (dut,clean,bench))
    _ensure([i for i,(a,b) in enumerate(zip(dut.splitlines(),clean.splitlines(),strict=True))
             if a!=b]==[loc], 'not a single-line mutation')
    top,observe,scope = (alias.get(k,k) for k in (spec['top'],spec['observe'],'dut'))
    return dut,clean,bench,loc+1,windows,dict(top=top, observe=observe,scope='tb.'+scope)


def _normalized_wave(path):
    return re.sub(rb'\A\$date\s+.*?\$end', b'$date synthetic $end',
                  path.read_bytes(), count=1, flags=re.S)


def _observe(directory, spec, windows, header):
    stream = (directory/'simulate.stdout').read_text().splitlines()
    events = [line.split() for line in stream if line.startswith('OBS ')]
    _ensure(len(events)==len(windows), 'missing observations')
    index = read_vcd(directory/'wave.vcd')
    _ensure(index.timescale_fs==1000000, 'unregistered time unit')
    _ensure(all(n.startswith(header['scope']+'.') for n in index.signals), 'unexpected VCD scope')
    values=[]
    for i,(samples, e) in enumerate(zip(windows,events,strict=True)):
        _ensure(len(e)==4 and e[:3]==['OBS',str(i),str(samples[-1])], 'wrong cycle')
        _ensure(len(e[3])==spec['output'] and set(e[3])<={'0','1'}, 'unknown output')
        actual = index.value(header['scope']+'.'+header['observe'],samples[-1]*1000000,before=True)
        _ensure(actual==e[3], 'trace and monitor disagree')
        values.append(int(actual,2))
    return values


def _scenarios(windows, observed, reference):
    return [dict(samples=s, failed=a!=b,
                 mismatch_bits=[i for i in range((a^b).bit_length()) if ((a^b)>>i)&1])
            for s,a,b in zip(windows,observed,reference,strict=True)]


def _make(root, key, family, spec, site, variant):
    dut,clean,bench,target,windows,header = _render(spec,site,variant=='renamed')
    record=dict(family=family,pair=f'{family}-{site}',variant=variant,target=target)
    folder = root/'oracle'/key
    runs={}
    for arm,design in [('mutant',dut),('clean',clean)]:
        sim = run_sv(design, bench, folder/arm)
        runs[arm] = dict(ok=sim['ok'],version=sim['version'],error=sim['error'])
    record['runs'] = runs
    try:
        _ensure(all(s['ok'] for s in runs.values()), 'simulation error')
        observed,reference = (_observe(folder/arm,spec,windows,header) for arm in runs)
        _ensure(reference==[expected for _,expected in spec['cases']], 'RTL and independent contract disagree')
        failed = [a!=b for a,b in zip(observed,reference,strict=True)]
        record.update(status='MIXED' if any(failed) and not all(failed) else
                      'ALL_FAIL' if any(failed) else 'UNDETECTED',observed=observed,failed=failed)
        public = root/'public'/key
        public.mkdir(mode=0o700, parents=True)
        (public/'unit.sv').write_text(dut)
        (public/'trace.vcd').write_bytes(_normalized_wave(folder/'mutant/wave.vcd'))
        _write(public/'case.json',dict(**header, scenarios=_scenarios(windows,observed,reference)))
    except (ValueError,OSError) as e:
        record.update(status='INVALID',reason=str(e))
    return key,record


def _id(family, site, variant):
    return _sha(f"{PLAN['seed']}:{family}:{site}:{variant}".encode())[:24]


def smoke(root):
    root = Path(root)
    root.mkdir(mode=0o700,parents=True)
    records = dict(_make(root,_id('smoke',0,v),'smoke',SMOKE,0,v) for v in PLAN['variants'])
    _write(root/'truth.json',records)
    _ensure(all(r['status']=='MIXED' for r in records.values()),'smoke failure')
    return records


def _specs():
    from tools.v14r2.panel_designs import CORES
    specs = {builder.__name__:builder() for builder in CORES}
    _ensure(PLAN['order']==list(specs) and len(PLAN['order'])==len(CORES), 'lineage mismatch')
    return specs


def _shape(dut):
    nodes=[]
    tree=syntax.SyntaxTree.fromText(dut)
    _ensure(not tree.diagnostics, 'template syntax error')
    tree.root.visit(lambda n:nodes.append(n.kind.name))
    width=PLAN['similarity']['syntax_n']
    return {tuple(nodes[i:i+width]) for i in range(len(nodes)-width+1)}


def registration():
    """Check precommitted families independent of results or fault labels."""
    from tools.v14r2 import panel_designs
    specs = _specs()
    shapes={}
    for f,s in specs.items():
        _ensure(len(MARKER.findall(s['rtl']))==PLAN['sites_per_family']==
                sum(bool(MARKER.search(line)) for line in s['rtl'].splitlines()), 'mutation schedule')
        _ensure(len(set(w for w,_ in s['cases']))==len(s['cases']), 'repeated scenario')
        shapes[f]=_shape(MARKER.sub(r'\1',s['rtl']))
    similarity=[len(a&b)/len(a|b) for a,b in itertools.combinations(shapes.values(),2)]
    _ensure(max(similarity)<PLAN['similarity']['jaccard_ceiling'], 'related core templates')
    return dict(plan_sha256=_digest(CONFIG), generator_sha256=_digest(Path(__file__)),
                designs_sha256=_digest(Path(panel_designs.__file__)), pairs_compared=len(similarity),
                max_syntax_jaccard=max(similarity), family_count=len(specs),
                families={f:len(s['cases']) for f,s in specs.items()})


def _jobs(specs):
    for family,spec in specs.items():
        for site in range(PLAN['sites_per_family']):
            for variant in PLAN['variants']:
                yield _id(family,site,variant),family,spec,site,variant


def generate(out):
    root=Path(out)
    registration_info=registration()
    root.mkdir(mode=0o700,parents=True)
    _write(root/'registration.json',registration_info)
    jobs=list(_jobs(_specs()))
    with ThreadPoolExecutor(max_workers=4) as pool:
        result=dict(pool.map(lambda job:_make(root,*job),jobs))
    _write(root/'truth.json',result)
    _ensure(len(result)==len(jobs), 'packet collision')
    summary=verify(root)
    _write(root/'receipt.json',summary)
    return summary


def verify(out):
    """Rebuild the full schedule and check raw simulations and public boundaries."""
    root=Path(out)
    registered=registration()
    _ensure(registered==_read(root/'registration.json'),'confirmation sources changed')
    records=_read(root/'truth.json')
    specs=_specs()
    jobs=list(_jobs(specs))
    _ensure(set(records)=={entry[0] for entry in jobs} and len(records)==len(jobs),'incomplete panel')
    pairs={}
    public_keys=set()
    hits=Counter()
    counts=Counter()
    total=0
    versions=set()
    for key,family,spec,site,variant in jobs:
        rec=records[key]
        dut,clean,bench,target,windows,header=_render(spec,site,variant=='renamed')
        _ensure((rec['family'],rec['pair'],rec['variant'],rec['target'])==
                (family,f'{family}-{site}',variant,target), 'label changed')
        counts[rec['status']]+=1
        fault=root/'oracle'/key/'mutant'
        clean_dir=root/'oracle'/key/'clean'
        if rec['status']=='INVALID':
            continue
        for arm,src,path in [('mutant',dut,fault),('clean',clean,clean_dir)]:
            _ensure(rec['runs'][arm]['ok'] and not rec['runs'][arm]['error'], 'missing simulator evidence')
            versions.add(rec['runs'][arm]['version'])
            _ensure((path/'design.sv').read_text()==src and (path/'bench.sv').read_text()==bench
                    and (path/'design.vvp').is_file(),'changed RTL or stimulus')
        observed,reference=(_observe(d,spec,windows,header) for d in (fault,clean_dir))
        _ensure(reference==[e for _,e in spec['cases']], 'bad reference')
        _ensure(pairs.setdefault(rec['pair'],observed)==observed, 'renaming changed behavior')
        package=root/'public'/key
        _ensure({p.name for p in package.iterdir()}=={'unit.sv','trace.vcd','case.json'} and
                all(p.is_file() and not p.is_symlink() for p in package.iterdir()), 'public boundary changed')
        _ensure((package/'unit.sv').read_text()==dut and
                (package/'trace.vcd').read_bytes()==_normalized_wave(fault/'wave.vcd'),'input changed')
        case=dict(**header, scenarios=_scenarios(windows,observed,reference))
        _ensure(_read(package/'case.json')==case, 'observation drift')
        failed=[row['failed'] for row in case['scenarios']]
        status='MIXED' if any(failed) and not all(failed) else 'ALL_FAIL' if any(failed) else 'UNDETECTED'
        _ensure((observed,failed,status)==(rec['observed'],rec['failed'],rec['status']),'evidence changed')
        hits[family]+=sum(failed)
        total+=len(failed)
        public_keys.add(key)
    public=root/'public'
    if public.exists():
        _ensure(all(p.is_dir() and not p.is_symlink() for p in public.iterdir()) and
                {p.name for p in public.iterdir()}==public_keys,'unregistered public packet')
    return dict(registration=registered,scheduled=len(jobs), paired_faults=len(jobs)//2,
                statuses=dict(counts),input_packets=len(public_keys),completed_runs=2*len(public_keys),
                observations=total,failures=sum(hits.values()),family_failures=dict(hits),
                tools=sorted(versions), labels_sha256=_digest(root/'truth.json'))


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['register','smoke','generate','verify'])
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    if args.mode=='register':
        value=registration()
    else:
        if args.out is None:
            parser.error('supply --out')
        if args.mode=='smoke':
            value=dict(smoke_inputs=len(smoke(args.out)))
        else:
            value=(generate if args.mode=='generate' else verify)(args.out)
    print(json.dumps(value,indent=2,sort_keys=True))
