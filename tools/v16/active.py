"""Select one bounded follow-up using only existing checkpoint samples."""
import argparse
from pathlib import Path
from hashlib import sha256
from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require
from tools.v14r5.packet import packet
from tools.v14r6.observe import record, table, MAX_BRIEF
from tools.v15.focus import render
from tools.v16.policy import ARTIFACTS, choose, options, load_model
from tools.v16.trace import actions, probe_history
from tools.v16.trace_graph import graph_trace

MODEL_SHA = 'ee290dcda1dc47d68dcf31bb3aab4b58832b36f94c65af0ac7a9a57a1ef3d6e9'


def weights():
    path = ARTIFACTS/'policy.json'
    require(digest(path) == MODEL_SHA, 'policy changed')
    model = load_model(path)
    require(digest(path) == MODEL_SHA, 'policy changed during load')
    return model


def evidence(folder, trace, spec, arm):
    require(arm in ('B','C','D') and packet(folder)==trace['inputs'],'unbound evidence')
    body,info = render(folder,trace,spec)
    if arm=='B':
        return body,info
    case = read(folder/'case.json')
    policy = 'fixed' if arm=='C' else 'learned'
    model = weights() if arm=='D' else None
    sizes = {f:len((folder/f).read_text().splitlines()) for f in case['files']+case.get('headers',[])}
    for edge in trace['dependencies']:
        file,lo,hi = edge['span']
        require(file in sizes and 1<=lo<=hi<=sizes[file],'unverified site')
    selected = choose(options(case,graph_trace(folder,case,trace)),policy,model)
    snippets = actions(case,trace)
    targeted = probe_history(case,trace,selected.signal,selected.at) if selected else ''
    info.update(policy=policy,model_sha=MODEL_SHA if model else None,
                follow_up='UNKNOWN',sampled=[],observations=[])
    if targeted and len((body+'\n'+targeted).encode())<=MAX_BRIEF:
        body+='\n'+targeted
        info.update(follow_up=selected.signal,sampled=list(selected.at))
    for key in ('transition','guard','history','contrast','bits'):
        if key in snippets and len((body+'\n'+snippets[key]).encode())<=MAX_BRIEF:
            body+='\n'+snippets[key]
            info['observations'].append(key)
            break
    info['bytes']=len(body.encode())
    require(packet(folder)==trace['inputs'] and info['bytes']<=MAX_BRIEF,'source drift or size limit')
    return body,info


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('packet','spec','out'):
        parser.add_argument('--'+arg, type=Path, required=True)
    parser.add_argument('--policy', choices=['fixed','learned'],default='fixed')
    args=parser.parse_args(argv)
    require(not args.out.resolve().is_relative_to(args.packet.resolve()), 'output inside input')
    args.out.mkdir(mode=0o700,parents=True)
    spec=args.spec.read_bytes()
    trace=record(args.packet)
    body,info=evidence(args.packet,trace,spec.decode(), 'D' if args.policy=='learned' else 'C')
    require(sha256(spec).hexdigest()==digest(args.spec),'spec drift')
    (args.out/'brief.txt').write_text(body)
    (args.out/'trace.tsv').write_text(table(read(args.packet/'case.json'),trace))
    save(args.out/'paths.json',trace['dependencies'])
    save(args.out/'selection.json',dict(info,inputs=trace['inputs'],spec=digest(args.spec),
         paths_sha=digest(args.out/'paths.json'),brief_sha=digest(args.out/'brief.txt')))


if __name__=='__main__':
    main()
