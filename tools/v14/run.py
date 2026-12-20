"""Offline V1.4 CLI. All paths belong to the trusted coordinator, never to a predictor."""
import argparse
import os
from pathlib import Path

from tools.v14 import preflight
from tools.v14.isolate import predict
from tools.v14.freeze import lock, confirm
from tools.v14.fit import train, verify_fit


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['preflight','replay','split','train','admission',
                                         'confirm','diagnose','verify','package'])
    parser.add_argument('--out',required=True,type=Path)
    for name in ('old','base','kit','r3'):
        parser.add_argument('--'+name,type=Path,default=os.environ.get(name.upper()))
    args = parser.parse_args(argv)
    out = args.out.resolve()
    root = out.parent
    def required(name):
        path = getattr(args,name)
        if not path or not path.is_dir():
            parser.error(f'BLOCKED_DATA: supply --{name} or {name.upper()} for {args.action}')
        return path.resolve()
    if args.action=='preflight':
        preflight.preflight(out,required('kit'),required('base'))
    elif args.action=='replay':
        preflight.replay(out,required('old'),required('r3'),required('base'))
    elif args.action=='split':
        from tools.v14.corpus import generate
        from tools.v14.corpus_verify import source_groups
        source_groups()
        for split in ('train','validation'):
            generate(out/split,split)
    elif args.action=='train':
        train(out,root/'splits/train',required('kit'))
    elif args.action=='admission':
        from tools.v14 import perturb, perturb_mechanism
        from tools.v12.offline import write
        old = required('old')
        verify_fit(root/'train',root/'splits/train')
        perturb.generate(root/'perturb')
        mech = root/'mechanism-final'
        perturb_mechanism.prepare(mech)
        perturb_mechanism.predict(mech)
        write(mech/'results.json',perturb_mechanism.evaluate(mech))
        for k,src in [('panel',old/'panel'), ('validation',root/'splits/validation'),
                      ('dev',old/'dev'), ('perturb',root/'perturb'), ('train',root/'splits/train')]:
            predict(out/k,src,root/'train/trained/fit/model.json')
    elif args.action=='confirm':
        if out.name!='confirm' or out.parent.name!='splits':
            parser.error('use --out "$OUT/splits/confirm"')
        lock(root.parent)
        confirm(root.parent)
    elif args.action=='diagnose':
        from tools.v14 import diagnose, diagnostic_verify
        from tools.v14.verify import save
        diagnose.run(out,required('kit'))
        save(out/'public/diagnostic_audit.json',diagnostic_verify.verify(out))
    elif args.action=='verify':
        from tools.v14.verify import verify
        verify(out,required('old'),required('kit'))
    else:
        from tools.v14.package import package
        package(root/'verify',out)


if __name__ == '__main__':
    main()
