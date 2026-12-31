"""Compare the separately nominated natural replication against every earlier input."""
import argparse
from pathlib import Path

from tools.v14r2.isolation import read, save
from tools.v14r2.spectrum import require
from tools.v18.cohorts import repos
from tools.v110.cohorts import hashes
from tools.v112.audit import history, screen
from tools.v112.freeze import DOC


def run(data,prior):
    for key in ('a','b','challenge','topology'):
        info = read(DOC/(key+'-preflight.json'))
        require(hashes(data/key)==info['files'],'earlier data drift')
        prior.extend(repos(data/key,{i:r['repo'] for i,r in info['projects'].items()},'earlier-'+key+'-'))
    require(len(prior)==216,'earlier roster')
    result=screen(prior,{key:data/key for key in ('ra','rb')})
    save(DOC/'replication-audit.json',result)
    print(result['checks']['history']['counts'])
    require(result['ownership']['status']=='PASS' and
            all(c['status']=='PASS' for c in result['checks'].values()),'unresolved lineage')


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('stress','v17','v18','v19','v110','v111','data'):
        p.add_argument(name,type=Path)
    args=vars(p.parse_args())
    run(args.pop('data'),history(**args))
