"""Apply a source-bound answer to a disposable copy, then check each fixture's own width."""
import argparse
from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read, save
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet, identity, measure, sources
from tools.v161.repair import apply_answer, validation


def check_answer(folder, answer, extra=None):
    """Use only the two named fixture files from extra. Never read a reference tree."""
    seal=packet(folder)
    case=read(folder/'case.json')
    receipts={}
    extras=list(extra) if isinstance(extra,(list,tuple)) else ([extra] if extra else [])
    fixtures=[('public',folder)]+[('extra' if i==1 else 'extra_'+str(i),f)
                                 for i,f in enumerate(extras,1)]
    seen=set()
    with TemporaryDirectory() as tmp:
        root=Path(tmp)
        candidate=root/'candidate'
        shutil.copytree(folder,candidate)
        tree=apply_answer(candidate,answer)
        require(tree!=identity(folder),'answer made no change')
        for name,fixture in fixtures:
            require(not fixture.is_symlink() and fixture.is_dir(),'invalid fixture')
            target=root/name
            shutil.copytree(folder,target)
            for f in ('bench.sv','case.json'):
                src=fixture/f
                require(src.is_file() and not src.is_symlink() and src.stat().st_nlink==1
                        and src.stat().st_size<=4*1024*1024,'bad fixture file')
                shutil.copyfile(src,target/f)
            inputs=packet(target)
            require(inputs['bench.sv'] not in seen,'duplicate public or additional fixture')
            seen.add(inputs['bench.sv'])
            manifest=read(target/'case.json')
            require(sources(manifest)==sources(case) and manifest['top']==case['top'],
                    'fixture uses a different design')
            expected=manifest['expected']
            old,width=measure(target)
            failures=sum(a!=b for a,b in zip(old,expected,strict=True))
            if name=='public':
                require(failures>0,'no public failure')
            for rtl in sources(case):
                shutil.copyfile(candidate/rtl,target/rtl)
            require(identity(target)==tree,'candidate changed')
            new,bits=measure(target)
            def receipt(seq,w):
                return dict(checked=len(seq),width=w,outcomes=sha256(encoded(seq)).hexdigest(),
                            failures=sum(a!=b for a,b in zip(seq,expected,strict=True)))
            result=receipt(new,bits)
            verified=validation(result,receipt(expected,width))
            receipts[name]=dict(original_failures=failures,original_width=width,inputs=inputs,
                                passed=verified['passed'],**result)
    require(packet(folder)==seal,'source changed')
    return dict(candidate=tree,simulations=len(receipts)*2,fixtures=receipts,
                status=('VERIFIED' if extras else 'PUBLIC_ONLY') if all(
                r['passed'] for r in receipts.values()) else 'FAILED')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('packet','answer','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--extra',action='append',type=Path,default=[],
                        help='additional case.json and bench.sv directory; repeatable')
    args=parser.parse_args(argv)
    for source in [args.packet,*args.extra]:
        if source:
            require(not args.out.resolve().is_relative_to(source.resolve()),'output inside input')
    require(not args.out.exists(),'existing receipt')
    h=digest(args.answer)
    result=check_answer(args.packet,read(args.answer),args.extra)
    require(h==digest(args.answer),'answer changed')
    save(args.out,dict(answer_sha=h,**result))
    print(result['status'])
    return int(result['status']=='FAILED')


if __name__=='__main__':
    raise SystemExit(main())
