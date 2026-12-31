"""Post-freeze receipt and source-transfer audit. No agent process, edits or training.

Render on disposable copies, without exposing upstream fixes to inference. Only
the second pass reads the selected fixed files to score old-side changed lines.
"""
import argparse
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.brief import bind, dependency_index
from tools.v14r5.packet import identity, packet, sources
from tools.v14r6.observe import MAX_BRIEF, contrast, record, table
from tools.v15 import evaluate as old
from tools.v16.active import MODEL_SHA, evidence
from tools.v16.fixtures import CASES

HISTORY = '7ebce0bf5508589515260fb39559ba0ebda094fa3a2fc5d1f10917364ff68670'
REF = re.compile(r'(\S+):(\d+)-(\d+)')
SITE = re.compile(r'(\S+:\d+-\d+) (assignment|condition) for (\S+)')
CHANGE = re.compile(r'(\S+) (\w+)->(\w+) (guard|write) for (\S+) (\S+:\d+-\d+)')


def sha(raw):
    return sha256(raw).hexdigest()


def fmt(value):
    return '?' if value is None else format(value, 'x')


def ast_sites(folder, case, trace, files):
    """Re-elaborate without trusting span coordinates from the archived index."""
    driver, comp, dut = bind(folder, case)
    proofs, _ = dependency_index(folder, case, driver, dut)
    prefix = dut.hierarchicalPath+'.'
    sites = set()
    for (file,lo,hi), p in proofs.items():
        require(file in files and 1 <= lo <= hi <= len(files[file]) and
                any(line.strip() for line in files[file][lo-1:hi]), 'bad AST source reference')
        sites.add((p['source'].removeprefix(prefix), p['target'].removeprefix(prefix),
                   bool(p['priority'][2]), f'{file}:{lo}-{hi}'))
    observed = {(d['signal'], d['target'], bool(d['priority'][2]), '{}:{}-{}'.format(*d['span']))
                for d in trace['dependencies']}
    require(sites == observed and len(sites) == len(trace['dependencies']), 'AST evidence changed')
    return sites


def span_lines(ref):
    file,lo,hi = REF.fullmatch(ref).groups()
    return {(file,i) for i in range(int(lo),int(hi)+1)}


def base_sites(body, sites, trace, first, passing):
    out = set()
    for line in body.splitlines():
        if not (m := CHANGE.fullmatch(line)):
            continue
        name, before, after, role, target, ref = m.groups()
        require((name,target,role=='guard',ref) in sites, 'unbound original reference')
        probes = trace['probes']
        earlier = [i for i in (first-1,passing) if i is not None and i>=0]
        require(before != after and after == fmt(probes[first][name])
                and any(before == fmt(probes[i][name]) for i in earlier), 'bad original delta')
        out.update(span_lines(ref))
    return out


def supplemental(extra, info, trace, case, sites):
    """Verify every appended value and reference against the original observations."""
    rows = extra.splitlines()
    first, passing, _ = contrast(case, trace)
    obs = trace['probes']
    actual, expected = trace['values'], case['expected']
    follow, guards = set(), set()
    signal = info.get('follow_up','UNKNOWN')
    at = info.get('sampled', [])
    if signal != 'UNKNOWN':
        require(1 <= len(at) <= 8 and at == sorted(set(at)) and
                all(type(i) is int and 0<=i<len(obs) for i in at), 'bad sample indices')
        samples = ' '.join(f'#{i}={fmt(obs[i][signal])}' for i in at)
        require(rows[:2] == [f'{signal} at checker samples (hex, ? unknown): {samples}',
               'Static references only. No write, clock or transaction inferred.'], 'wrong sample values')
        rows = rows[2:]
        while rows and (m := SITE.fullmatch(rows[0])):
            ref,role,target = m.groups()
            require(any(signal in (a,b) and (target,role=='condition',ref)==(b,c,d)
                        for a,b,c,d in sites), 'unbound selected reference')
            follow.update(span_lines(ref))
            rows.pop(0)
        require(follow, 'missing selected reference')
    else:
        require(not at, 'orphan samples')
    labels = info.get('observations', [])
    if not labels:
        require(not rows, 'unaccounted text')
        return follow, guards, 0
    require(len(labels)==1 and len(rows)>=2, 'invalid observation')
    mask = actual[first]^expected[first]
    kind = labels[0]
    allowed = set()
    if kind == 'bits':
        heading = (f'Checkpoints before and at first mismatch #{first}, hex. '
                   f'Masked to first differing bits {mask:x}.')
        for i in range(max(0,first-7),first+1):
            allowed.add(f'#{i} observed {actual[i]&mask:x} expected {expected[i]&mask:x}')
    elif kind == 'contrast':
        require(passing is not None and actual[passing]==expected[passing], 'not a pass')
        heading = (f'Passing #{passing} vs failing #{first}. Sampled net differences, '
                   'hex. Transactions may differ.')
        for n,v in obs[first].items():
            old_value = obs[passing][n]
            if v is not None and old_value is not None and v!=old_value:
                allowed.add(f'{n} {old_value:x}->{v:x}')
    elif kind == 'guard':
        heading = 'Changed values at static control references (hex). No branch execution inferred.'
        i = first-1 if first else passing
        require(i is not None, 'missing contrast')
        for n,t,g,ref in sites:
            if not g:
                continue
            a,b = (trace['pins'][j].get(n,obs[j].get(n)) for j in (i,first))
            if a is not None and b is not None and a!=b:
                row = f'{n} #{i}={a:x} -> #{first}={b:x} {ref} for {t}'
                allowed.add(row)
                if row in rows[1:]:
                    guards.update(span_lines(ref))
    elif kind == 'history':
        heading = f'Last observed changes up to #{first} in hex. Samples do not identify writes.'
        for n,v in obs[first].items():
            other = [i for i in range(first) if obs[i][n]!=v]
            if other and v is not None:
                i = other[-1]
                if obs[i][n] is not None:
                    allowed.add(f'{n} #{i}={obs[i][n]:x} -> #{i+1}={v:x}')
    elif kind == 'transition':
        heading = 'Same sampled value, different successor (hex). Checkpoints may skip cycles.'
        for n,v in obs[first].items():
            for i in range(first-1):
                a,b = obs[i][n],obs[i+1][n]
                if None not in (a,b,v) and a==obs[first-1][n] and b!=v:
                    allowed.add(f'{n} #{i}->#{i+1} {a:x}->{b:x}, #{first-1}->#{first} {a:x}->{v:x}')
    else:
        raise ValueError('unknown observation')
    require(rows[0]==heading and all(line in allowed for line in rows[1:]), 'wrong additional value')
    return follow, guards, len(rows)-1


def render_all(folder, spec, prior=None, pre=None):
    case = read(folder/'case.json')
    files = {f:(folder/f).read_text().splitlines() for f in sources(case)}
    trace = record(folder)
    first,passing,_ = contrast(case,trace)
    require(first is not None, 'no public mismatch')
    frozen = json.dumps(trace, separators=(',',':'), allow_nan=False).encode()
    if prior:
        require(sha(frozen)==prior['trace_sha'], 'V1.5 trace drift')
    if pre:
        original = pre['checks']['public_original']
        require(original['tree']==identity(folder) and original['width']==trace['width']
                and original['outcomes']==sha(encoded(trace['values']))
                and trace['observer']==pre['observer']
                and sha(table(case,trace).encode())==pre['trace_sha'], 'V1.6 trace drift')
    index = ast_sites(folder,case,trace,files)
    outputs = {}
    for arm in 'BCD':
        text, info = evidence(folder,json.loads(frozen),spec,arm)
        data = dict(brief_sha=sha(text.encode()), selection_sha=sha(encoded(info)), size=len(text.encode()),
                    followup=info.get('follow_up','UNKNOWN')!='UNKNOWN', sampled=len(info.get('sampled',[])),
                    observations=info.get('observations',[]))
        require(data['size']==info['bytes']<=MAX_BRIEF, 'context budget')
        if pre:
            require(data == pre['contexts'][arm], 'preflight context drift')
        if arm=='B':
            base = text
            inherited = base_sites(base,index,trace,first,passing)
            if prior:
                require(data['brief_sha']==prior['v15']['brief_sha'], 'V1.5 brief drift')
        require(text==base or text.startswith(base+'\n'), 'changed numbered body')
        numbered, errors = old.references(base,info,files)
        require(not errors, 'invalid numbered source')
        extra = text[len(base)+1:]
        follow, guards, n = supplemental(extra,info,trace,case,index)
        outputs[arm] = (dict(data, verified_lines=len(numbered), auxiliary_rows=n, citation_errors=errors,
                             added_static_lines=len(follow|guards), selected_static_lines=len(follow)),
                        numbered, inherited, follow, guards, (info.get('follow_up'),info.get('sampled')))
    return dict(trace_sha=sha(frozen), ast_sites=len(index), preflight_checked=bool(pre)), outputs


def score(folder, audit, load_fixed):
    row, outputs = audit
    truth, excluded = old.changed(folder,load_fixed())
    row.update(excluded, old_lines=len(truth), same_action=outputs['C'][-1]==outputs['D'][-1])
    baseline = outputs['B'][1]
    control = outputs['C'][3]
    all_control = control | outputs['C'][4]
    for arm,(data,numbered,inherited,follow,guards,_) in outputs.items():
        added = guards | follow
        row[arm] = dict(data, source_hits=len(numbered & truth), source_misses=len(truth-numbered),
                        new_source_hits=len((numbered-baseline)&truth),
                        missing_vs_baseline=len((baseline-numbered)&truth),
                        original_static_hits=len(inherited&truth), selected_static_hits=len(follow&truth),
                        added_static_hits=len(added&truth),
                        selected_static_misses=len(truth-follow),
                        new_static_only_hits=len((added-inherited-numbered)&truth))
        if arm=='D':
            row.update(selected_gains_vs_C=len((follow-control)&truth),
                       selected_losses_vs_C=len((control-follow)&truth),
                       all_added_gains_vs_C=len((added-all_control)&truth),
                       all_added_losses_vs_C=len((all_control-added)&truth))
    return row


def legacy(batch, repos, root):
    docs = old.DOCS/batch
    seal = json.loads(old.checked(docs/'seal.json',old.SEALS[batch]))
    plan = json.loads(old.checked(docs/'plan.json',seal['plan.json']))
    projects = json.loads(old.checked(docs/'projects.json',plan.get('projects',old.R5_PROJECTS)))
    blobs = json.loads(old.checked(docs/'github-blobs.json',plan.get('github_blobs',old.R5_BLOBS)))
    history = json.loads(old.checked(old.DOCS.parent/'v1.5/history.json',HISTORY))
    for i in plan['order']:
        meta = projects[i]
        repo = repos/meta['repo']
        require(old.git(repo,'rev-parse',meta['fix']+'^1').decode().strip()==meta['parent'], 'parent differs')
        src = docs/'public'/i
        expected = plan['inputs'][i]
        spec = old.checked(src/'spec.md',expected['spec.md']).decode()
        folder = root/(batch+i)
        folder.mkdir()
        for name in ('case.json','bench.sv'):
            (folder/name).write_bytes(old.checked(src/name,expected['public/'+name]))
        for name,data in old.upstream(repo,meta,blobs[i],'parent'):
            require(sha(data)==expected['public/'+name], 'input changed')
            (folder/name).write_bytes(data)
        prior, = [r for r in history['rows'] if r['batch']==batch and r['case']==i]
        audit = render_all(folder,spec,prior=prior)
        audit[0].update(batch=batch,case=i,repo=meta['repo'])
        yield folder,audit,partial(old.upstream,repo,meta,blobs[i],'fix')


def fixed(root, files, tree):
    data = [(name,(root/'private/rtl'/name).read_bytes()) for name in files]
    require(sha(encoded({n:sha(v) for n,v in data}))==tree, 'fixed RTL changed')
    return data


def fresh(base,root):
    for k,(repo,revision,paths) in enumerate(CASES,1):
        i = str(k)
        origin = base/i
        raw = (base/'trial'/f'preflight-{i}.json').read_bytes()
        pre = json.loads(raw)
        seal = packet(origin/'public')
        folder = root/('new'+i)
        shutil.copytree(origin/'public',folder)
        require(packet(folder)==seal, 'copy mismatch')
        files = sources(read(folder/'case.json'))
        require(files==[Path(n).name for n in paths], 'unexpected fixture')
        audit = render_all(folder,(origin/'spec.md').read_text(),pre=pre)
        audit[0].update(batch='v16',case=i,repo=repo,revision=revision,preflight_sha=sha(raw))
        yield folder,audit,partial(fixed,origin,files,pre['checks']['public_fixed']['tree'])


def aggregate(rows):
    result = dict(projects=len(rows), same_action=sum(r['same_action'] for r in rows))
    for key in ('old_lines','insert_only_lines','excluded_blank_or_comment','ast_sites',
                'selected_gains_vs_C','selected_losses_vs_C','all_added_gains_vs_C','all_added_losses_vs_C'):
        result[key] = sum(r[key] for r in rows)
    for arm in 'BCD':
        counts = ('size','verified_lines','sampled','auxiliary_rows','followup','source_hits',
                  'source_misses','new_source_hits','missing_vs_baseline','original_static_hits',
                  'added_static_lines','added_static_hits','selected_static_lines',
                  'selected_static_hits','selected_static_misses','new_static_only_hits','citation_errors')
        out = {k:sum(r[arm][k] for r in rows) for k in counts}
        out['source_any'] = sum(r[arm]['source_hits']>0 for r in rows)
        out['selected_static_any'] = sum(r[arm]['selected_static_hits']>0 for r in rows)
        result[arm] = out
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('r5-repos','r6-repos','packets'):
        parser.add_argument('--'+flag,type=Path,required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Finish every public prediction before opening ANY fixed RTL body.
        first = [*legacy('r5',args.r5_repos,root), *legacy('r6',args.r6_repos,root)]
        second = list(fresh(args.packets,root))
        prior = [score(*job) for job in first]
        current = [score(*job) for job in second]
    print(json.dumps(dict(model=MODEL_SHA, history_sha=HISTORY, historical=aggregate(prior),
                          new=aggregate(current), rows=prior+current), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
