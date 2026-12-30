"""Compact, public-only RTL repair context. No model, private tests or reference designs."""
import argparse
from pathlib import Path
import re
import shutil
import tempfile

from tools.v14r3.agent import POLICY, digest, packet, read, require, save
from tools.v14r3.engine import check_case, elaborate
from tools.v14r3.pair import measure

MAX_BYTES = 24000
# Only a simple, side-effect-free observation in a trusted self-contained testbench.
OBS = re.compile(r'\$display\(\s*"OBS %0d %b"\s*,\s*(\w+)\s*,\s*(\w+)\s*\)\s*;')


def instrument(bench, top, ports):
    """Pack read-only input samples alongside the original observation, at the same instant."""
    instances = re.findall(r'(?m)^\s*'+re.escape(top)+r'\s+([A-Za-z_]\w*)\s*\(', bench)
    if len(instances) != 1 or not ports or not OBS.search(bench):
        return bench, []
    fields = []
    for name, width in ports:
        require(re.fullmatch(r'[A-Za-z_]\w*',name) and 0 < width <= 512,'unsafe input port')
        value = instances[0]+'.'+name
        # Do not silently coerce X/Z to zero. The accompanying validity bit disambiguates.
        fields.append("((^"+value+" === 1'bx) ? "+str(width+1)+"'b0 : {1'b1,"+value+"})")
    def augment(m):
        return '$display("OBS %0d %b",'+m[1]+',{'+','.join([m[2],*fields])+'});'
    return OBS.sub(augment,bench),ports


def unpack(raw, bits, ports):
    columns = sum(width+1 for _,width in ports)
    require(bits > columns, 'empty observation')
    values, pins = [], []
    for item in raw:
        row = {}
        for name,width in reversed(ports):
            row[name] = item & ((1<<width)-1) if item & (1<<width) else None
            item >>= width+1
        values.append(item)
        pins.append(row)
    return dict(width=bits-columns,values=values,pins=pins)


def record(folder):
    seal = packet(folder,'observe')
    case = read(folder/'case.json')
    check_case(case,read(POLICY)['limits'])
    top = case['top']
    graph = elaborate(folder,dict(argv=['vcs','unit.sv'],rtl_files=['unit.sv'],top=top))
    ports = [(k.split('.')[1],v['width']) for k,v in graph.nodes.items()
             if k.startswith(top+'.') and k.count('.')==1 and v.get('direction')=='In']
    bench = (folder/'bench.sv').read_text()
    if sum(w+1 for _,w in ports) > 2048:
        ports=[]
    text,ports = instrument(bench,top,ports)
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp)
        shutil.copyfile(folder/'unit.sv',tmp/'unit.sv')
        (tmp/'bench.sv').write_text(text)
        raw,width=measure(tmp,'unit.sv',len(case['expected']))
        result=unpack(raw,width,ports)
        result.update(observer=digest(tmp/'bench.sv'),inputs=seal)
    require(packet(folder,'observe')==seal,'input drift')
    return result


def failures(expected, trace):
    require(len(trace['pins'])==len(expected)==len(trace['values']),'checkpoint mismatch')
    require(all(type(n) is int and 0<=n<1<<trace['width']
                for seq in [expected, trace['values']] for n in seq),'width mismatch')
    return [i for i,(a,b) in enumerate(zip(expected,trace['values'])) if a!=b]


def witnesses(expected, trace):
    bad = failures(expected,trace)
    if not bad:
        return []
    values = trace['values']
    selected = set(range(max(0,bad[0]-3),bad[0]+1))
    masks = set()
    for i in bad:
        changed = values[i]^expected[i]
        if changed not in masks:
            selected.add(i)
            masks.add(changed)
        if len(masks)>=4:
            break
    after = next((i for i in range(bad[0]+1,len(expected)) if values[i]==expected[i]),None)
    if after is not None:
        selected.add(after)
    return sorted(selected)


def render(case,trace,rtl,spec):
    """Use exact source line numbers. Skip empty and whole comment lines, never relabel."""
    expected, values = case['expected'],trace['values']
    picked=witnesses(expected,trace)
    names=sorted(trace['pins'][0])
    notes=['Checked output '+case['observe']+'; hex checkpoint values, bit 0 is LSB.',
           'Pins sampled at observation, not necessarily at transaction acceptance. ? means unknown.',
           'index actual expected xor | '+' '.join(names)]
    for i in picked:
        inputs = trace['pins'][i]
        require(sorted(inputs)==names,'pin set drift')
        row=' '.join('?' if inputs[n] is None else format(inputs[n],'x') for n in names)
        notes.append(f'{i} {values[i]:x} {expected[i]:x} {values[i]^expected[i]:x} | {row}')
    lines=[f'{i} {s.strip()}' for i,s in enumerate(rtl.splitlines(),1)
           if s.strip() and not s.lstrip().startswith('//')]
    out='\n'.join(['Specification',spec.strip(),'Public witnesses',*notes,
           'Original unit.sv with physical line numbers (empty and //-only rows omitted)',*lines])
    if len(out.encode())>MAX_BYTES:
        out='\n'.join(notes)+'\nRead the original design and specification in the workspace.'
    require(len(out.encode())<=MAX_BYTES,'excess context')
    return out


def brief(folder,trace,spec):
    require(packet(folder,'observe')==trace['inputs'],'evidence no longer matches packet')
    return render(read(folder/'case.json'),trace,(folder/'unit.sv').read_text(),spec)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--packet',required=True,type=Path)
    parser.add_argument('--spec',required=True,type=Path)
    parser.add_argument('--out',required=True,type=Path)
    args=parser.parse_args(argv)
    require(not args.out.resolve().is_relative_to(args.packet.resolve()),'output inside input')
    args.out.mkdir(parents=True,mode=0o700)
    trace=record(args.packet)
    save(args.out/'trace.json',trace)
    (args.out/'brief.txt').write_text(brief(args.packet,trace,args.spec.read_text()))


if __name__=='__main__':
    main()
