"""Offline R2 research commands. No model, credentials, or launch API."""
import argparse
import json
from pathlib import Path

from tools.v14r2.freeze import COHORTS, lock, verify_lock
from tools.v14r2.isolation import assist, execute, read, require


def experiment(out):
    from tools.v14r2 import panel, public_ip
    from tools.v14r2.evaluate import export
    out.mkdir(mode=0o700, parents=True)
    lock(out)
    for name in COHORTS:
        verify_lock(out)
        generator = {'panel':panel, 'public_ip':public_ip}[name]
        generator.generate(out/name)
        generator.verify(out/name)
    for name in COHORTS:
        verify_lock(out)
        execute(out/name/'public', out/('rank-'+name))
    export(out, out/'stats')
    return read(out/'stats/results.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    for name in ('experiment','report','assist','witness'):
        cmd = modes.add_parser(name)
        cmd.add_argument('--out', type=Path, required=True, help='new private directory')
        if name != 'experiment':
            cmd.add_argument('--input', type=Path, required=True,
                             help='sealed experiment' if name=='report' else 'one public packet')
    args = parser.parse_args()
    if args.mode == 'witness':
        from tools.v14r2.witness import witness
        from tools.v14r2.isolation import save
        require(not args.out.resolve().is_relative_to(args.input.resolve()), 'output inside input')
        report = witness(args.input)
        args.out.mkdir(mode=0o700, parents=True)
        save(args.out/'observations.json', report)
        result = dict(kind=report['kind'], events=len(report['events']), model_calls=0)
    elif args.mode == 'assist':
        # Never print source to a potentially shared terminal or CI log.
        response = assist(args.input, args.out)
        result = dict(research_only=True, default_changed=False, model_calls=0,
                      route=response['route'], status=response['status'])
    elif args.mode == 'report':
        from tools.v14r2.evaluate import export
        require(not args.out.resolve().is_relative_to(args.input.resolve()), 'use a separate report root')
        export(args.input, args.out)
        result = read(args.out/'results.json')
    else:
        result = experiment(args.out)
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
