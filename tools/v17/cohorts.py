"""Stage the three fixed cohorts outside the checkout. Never read old patches."""
from hashlib import sha256
from pathlib import Path
import argparse
import shutil

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import require, encoded
from tools.v17.split import audit

DOC = Path(__file__).resolve().parents[2]/'docs/v1.7'


def history(old, v16):
    for prefix, folder, index in (
        ('r5', old/'history', 'v1.4/r5/projects.json'),
        ('r6', old/'history', 'v1.4/r6/projects.json'),
        ('v16', v16, 'v1.6/trial/projects.json'),
        ('v161', old/'external', 'v1.6.1/precheck.json'),
    ):
        for key, meta in read(DOC.parent/index).items():
            code = prefix+'-'+key
            yield code, meta['repo'], folder/(code if prefix.startswith('r') else key)


def synthetic(root, prefix, split):
    for row in read(root/'manifest.json'):
        yield dict(id=prefix+row['id'], lineage=prefix+row['family'], repo='',
                   variant=row['variant'], pair=prefix+row['pair'], split=split,
                   public=root/row['id']/'public')


def stage(old, v16, synth, external, out):
    selected = read(DOC/'selection.json')
    projects = read(external/'export/projects.json')
    spec = DOC/'upstream-selection.txt'
    require(digest(spec)==selected['upstream_selection'] and
            digest(synth/'lock.json')==selected['holdout_lock'], 'source drift')
    ids = read(external/'ids.json')
    require(len(ids)==len(set(ids))==len(projects)==3, 'cohort')
    for key, line in zip(ids,spec.read_text().splitlines()[-3:],strict=True):
        meta = projects[key]
        require(line.split()==[key,meta['repo'],meta['parent'],meta['fix'],*meta['paths']], 'selection mismatch')
    out.mkdir(mode=0o700)
    dev, live = out/'dev', out/'live'
    (live/'export').mkdir(parents=True)
    seen, sources, new = [], {}, []
    for code, repo, path in history(old,v16):
        sources[code] = repo
        shutil.copytree(path/'public',dev/code/'public')
        (dev/code/'private').mkdir()
        for f in ('case.json','bench.sv'):
            shutil.copyfile(path/'private'/f,dev/code/'private'/f)
        seen.append(dict(id=code,split='development',repo=repo,lineage=repo,public=dev/code/'public'))
    require(len(seen)==23,'development sources')
    save(dev/'ids.json',list(sources))
    save(dev/'repos.json',sources)
    seen.extend(synthetic(old/'stress','previous-','development'))
    test = list(synthetic(synth,'new-','test'))
    require(len(test)==32 and len(seen)==71,'size')
    audits = {'synthetic':audit(seen+test)}
    mapped = {}
    stress = {}
    for index, key in enumerate(ids,1):
        i = str(index)
        mapped[i] = projects[key]
        repo = mapped[i]['repo']
        shutil.copytree(external/key,live/i)
        new.append(dict(id=i,split='test',repo=repo,lineage=repo,public=live/i/'public'))
        shutil.copytree(live/i/'stress',out/'extra'/i)
        for f in ('case.json','bench.sv'):
            stress[i+'/'+f] = digest(live/i/'stress'/f)
    audits['upstream'] = audit(seen+[dict(row,split='development') for row in test]+new)
    save(live/'ids.json',list(mapped))
    save(live/'export/projects.json',mapped)
    save(out/'audit.json',dict(audits=audits,projects=mapped,previous=sources,
         prechecks={i:digest(live/i/'precheck.json') for i in mapped},
         stress=sha256(encoded(stress)).hexdigest(),synthetic_manifest=digest(synth/'manifest.json')))
    for name, result in audits.items():
        print(name,result['status'],result['counts'])


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('old','v16','synth','external','out'):
        p.add_argument(name,type=Path)
    stage(**vars(p.parse_args()))
