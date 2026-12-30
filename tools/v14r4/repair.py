"""Shared submission contract for unassisted and evidence-assisted sessions."""
import re

from tools.v14r3.agent import require


def record(properties):
    return dict(type='object', additionalProperties=False, properties=properties,
                required=list(properties))


TEXT = {'type':'string'}
SCHEMA = record(dict(root_cause=TEXT, edits=dict(type='array', items=record(
    dict(line={'type':'integer'}, before=TEXT, after=TEXT)))))


def materialize(source, answer):
    """Apply source-bound edits only. This function never chooses a repair."""
    require(isinstance(answer,dict) and set(answer)=={'root_cause','edits'},'answer schema')
    require(isinstance(answer['root_cause'],str) and answer['root_cause'].strip(),'empty cause')
    require(isinstance(answer['edits'],list) and 1<=len(answer['edits'])<=32,'edit count')
    lines=source.splitlines(keepends=True)
    seen=set()
    for edit in answer['edits']:
        require(isinstance(edit,dict) and set(edit)=={'line','before','after'},'edit schema')
        i=edit['line']
        require(type(i) is int and 1<=i<=len(lines) and i not in seen,'ambiguous line')
        old=lines[i-1]
        require(isinstance(edit['before'],str) and old.strip() and
                edit['before'].strip()==old.strip(),'source mismatch')
        new=edit['after']
        require(isinstance(new,str) and len(new)<=4096 and new.strip()!=old.strip(),'empty edit')
        require(not re.search(r'[`\x00\r]|\$(?!(?:signed|unsigned|clog2|bits)\b)|\b(?:bind|force|release|initial|final|endmodule|module|import|export)\b',new),
                'unsupported replacement')
        indent=old[:len(old)-len(old.lstrip())]
        lines[i-1]=indent+new.strip()+old[len(old.rstrip('\r\n')):]
        seen.add(i)
    return ''.join(lines)
