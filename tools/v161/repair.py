"""Bind one source edit per original physical line and verify each fixture separately."""
from collections import defaultdict
import re

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import require
from tools.v14r5.packet import identity, packet, sources


# Same replacement restrictions as tools.v14r4.repair.materialize.
_UNSUPPORTED = re.compile(
    r'[`\x00\r]|\$(?!(?:signed|unsigned|clog2|bits)\b)|'
    r'\b(?:bind|force|release|initial|final|endmodule|module|import|export)\b'
)


def _render(source, edits):
    # Preserve the old CRLF and indentation, including for an all-space line.
    # The terminator of a blank line is never part of its indentation.
    lines = source.splitlines(keepends=True)
    seen = set()
    for edit in edits:
        n, before, after = edit['line'], edit['before'], edit['after']
        require(type(n) is int and 1 <= n <= len(lines) and n not in seen, 'ambiguous line')
        seen.add(n)
        old = lines[n - 1]
        text = old.rstrip('\r\n')
        terminator = old[len(text):]
        require(isinstance(before, str) and '\n' not in before and '\r' not in before
                and before.strip() == text.strip(), 'source mismatch')
        if not text.strip():
            require(not text.strip(' \t') and not before.strip(' \t'), 'invalid blank anchor')
        require(isinstance(after, str) and len(after) <= 4096 and after.strip() != text.strip(),
                'empty edit')
        require(not _UNSUPPORTED.search(after), 'unsupported replacement')
        indent = text[:len(text) - len(text.lstrip())]
        lines[n - 1] = indent + after.strip() + terminator
    candidate = ''.join(lines).encode()
    require(len(candidate) <= 4 * 1024 * 1024, 'oversized source')
    return candidate


def apply_answer(folder, answer):
    """Validate every edit before touching a disposable copy of a trusted public packet."""
    seal = packet(folder)
    require(isinstance(answer, dict) and set(answer) == {'root_cause', 'edits'}
            and isinstance(answer['root_cause'], str) and answer['root_cause'].strip()
            and isinstance(answer['edits'], list) and 1 <= len(answer['edits']) <= 32, 'answer')
    editable = sources(read(folder / 'case.json'))
    grouped = defaultdict(list)
    for edit in answer['edits']:
        require(isinstance(edit, dict) and set(edit) == {'file', 'line', 'before', 'after'}
                and edit['file'] in editable, 'edit outside manifest')
        grouped[edit['file']].append(edit)
    changes = {name: _render((folder / name).read_bytes().decode(), edits)
               for name, edits in grouped.items()}
    require(packet(folder) == seal, 'source drift')
    for name, content in changes.items():
        (folder / name).write_bytes(content)
    return identity(folder)


def _output(record):
    require(isinstance(record, dict) and type(record.get('width')) is int
            and 1 <= record['width'] <= 4096 and type(record.get('checked')) is int
            and record['checked'] > 0 and type(record.get('failures')) is int
            and 0 <= record['failures'] <= record['checked']
            and isinstance(record.get('outcomes'), str)
            and re.fullmatch('[0-9a-f]{64}', record['outcomes']), 'invalid simulation result')


def validation(result, fixed):
    """Check count, width and observation digest against this fixture's sealed reference."""
    _output(fixed)
    require(fixed['failures'] == 0 and 'error' not in fixed, 'invalid reference')
    if 'error' in result:
        require(not {'checked', 'failures', 'width', 'outcomes'}.intersection(result),
                'ambiguous result')
        return dict(checked=0, failures=None, passed=False)
    _output(result)
    passed = result['failures'] == 0 and all(result[k] == fixed[k]
                                             for k in ('checked', 'width', 'outcomes'))
    return dict(checked=result['checked'], failures=result['failures'], passed=passed)


def verified(rec, pre):
    """Require a bound and eligible patch passing both public and held-back stimuli."""
    if rec.get('eligible') is not True or rec.get('bound') is not True:
        return False
    return all(validation(rec[name], pre['checks'][ref])['passed']
               for name, ref in [('public', 'public_fixed'), ('extra', 'private_fixed')])
