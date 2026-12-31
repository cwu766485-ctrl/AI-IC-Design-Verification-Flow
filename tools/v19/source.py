"""Transactions over disjoint, byte-checked AST spans on original physical lines."""
from collections import defaultdict
from pathlib import Path
import re

from tools.v14r5.packet import sources
from tools.v161.repair import _UNSUPPORTED

NAME = re.compile(r'[A-Za-z_]\w*')
LIMIT = 160
LITERAL = re.compile(r"(?i)(?:[0-9_]+)?'s?[bdho][0-9a-f_xz?]+|'[01xz]|/\*.*?\*/|//.*")


def identity(edits):
    return tuple(sorted((e['file'], e['line'], e['after'].strip()) for e in edits))


class Source:
    def __init__(self, folder, case, driver):
        self.manager = driver.sourceManager
        self.files = {(folder/f).resolve():(folder/f).read_bytes() for f in sources(case)}
        self.proposals = {}

    def span(self, node):
        r = node.sourceRange if hasattr(node,"sourceRange") else node.range
        a,b = r.start,r.end
        if not (self.manager.isFileLoc(a) and self.manager.isFileLoc(b) and
                a.buffer==b.buffer and a.offset < b.offset):
            return
        path = Path(str(self.manager.getFullPath(a.buffer))).resolve()
        data = self.files.get(path)
        if data is None or b.offset>len(data):
            return
        s = data[a.offset:b.offset]
        if b'\n' in s or b'\r' in s or b'//' in s or b'/*' in s or b'\x60' in s:
            return
        n = self.manager.getLineNumber(a)
        if n!=data.count(b'\n',0,a.offset)+1:
            return
        return path,n,a.offset,b.offset,s.decode()

    def text(self, node):
        spec=self.span(node)
        return spec[-1] if spec else ''

    def emit(self, kind, replacements):
        if not replacements or len(self.proposals)>=LIMIT:
            return
        groups=defaultdict(list)
        for node,expr in replacements:
            span=self.span(node)
            if (not span or not expr or len(expr)>2048 or any(t in expr for t in ('//','/*','*/','\n'))
                    or _UNSUPPORTED.search(expr)):
                return
            path,n,a,b,original=span
            if expr!=original:
                groups[path,n].append((a,b,expr))
        if not 1<=len(groups)<=8:
            return
        edits=[]
        for (path,n),splices in groups.items():
            data=self.files[path]
            ordered=sorted(set(splices))
            lo=data.rfind(b'\n',0,ordered[0][0])+1
            hi=data.find(b'\n',ordered[0][0])
            hi=hi if hi>=0 else len(data)
            before=data[lo:hi].decode().strip()
            line=data[lo:hi]
            boundary=hi
            for a,b,new in reversed(ordered):
                if b>boundary or not lo<=a<b<=hi:
                    return
                line=line[:a-lo]+new.encode()+line[b-lo:]
                boundary=a
            after=line.decode().strip()
            if after==before or len(after)>4096 or _UNSUPPORTED.search(after):
                return
            edits.append(dict(file=path.name,line=n,before=before,after=after))
        self.proposals.setdefault(identity(edits),dict(kind=kind,edits=edits))


def symbols_preserved(edits, parameters):
    """A specialization cannot turn a parameter-dependent expression into a constant."""
    for edit in edits:
        names=parameters.get(edit['file'],set())
        old,new=(NAME.findall(LITERAL.sub(' ',edit[k])) for k in ('before','after'))
        if any(new.count(p)<old.count(p) for p in names.intersection(old)):
            return False
    return True
