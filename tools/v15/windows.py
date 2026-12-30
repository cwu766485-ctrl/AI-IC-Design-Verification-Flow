"""Lossless, sparse views of the exact R6 checkpoint table, with bounded queries."""
from tools.v14r2.spectrum import require
from tools.v14r6.observe import MAX_ROWS, PAGE_BYTES, SIMPLE


def select(data, indices, columns=()):
    """Keep the actual, expected and XOR fields even when selecting probes."""
    rows = data.splitlines()
    header = rows[0].split('\t')
    require(header[:4] == ['index', 'actual', 'expected', 'xor']
            and len(set(header)) == len(header) and all(SIMPLE.fullmatch(n) for n in header),
            'invalid trace header')
    require(1 <= len(indices) <= MAX_ROWS and all(type(i) is int and 0 <= i < len(rows)-1
            for i in indices) and list(indices) == sorted(set(indices)), 'invalid checkpoints')
    require(len(set(columns)) == len(columns) and set(columns) <= set(header[4:]), 'unknown probe')
    fields = list(range(4)) + [j for j, name in enumerate(header[4:], 4)
                               if not columns or name in columns]
    result = [[header[j] for j in fields]]
    for i in indices:
        row = rows[i+1].split('\t')
        require(len(row) == len(header) and row[0] == str(i), 'invalid checkpoint')
        result.append([row[j] for j in fields])
    return result


def pack(rows):
    """First row complete. Carry unchanged signal columns across shown rows only."""
    def render(table):
        return '\n'.join('\t'.join(row) for row in table)+'\n'

    plain = render(rows)
    delta = [rows[0], rows[1]]
    for prev, row in zip(rows[1:], rows[2:]):
        delta.append(row[:4] + [str(j)+'='+value for j, value in enumerate(row[4:])
                                if prev[4+j] != value])
    sparse = '# delta: 0=first pin/net. Unlisted signals keep previous shown value.\n'+render(delta)
    return min((plain, sparse), key=lambda s: len(s.encode()))


def unpack(text):
    """Restore selected header and every original field including unknowns."""
    lines = text.splitlines()
    sparse = lines[0].startswith('# delta:')
    rows = [line.split('\t') for line in lines[int(sparse):]]
    require(len(rows) >= 2 and len(rows[0]) == len(rows[1]), 'missing initial values')
    for i in range(2, len(rows)):
        row = rows[i]
        if sparse:
            restored = row[:4]+rows[i-1][4:]
            last = -1
            for pair in row[4:]:
                j, value = pair.split('=')
                j = int(j)
                require(last < j < len(restored)-4 and value, 'bad delta')
                restored[j+4] = value
                last = j
            rows[i] = restored
        require(len(rows[i]) == len(rows[0]), 'missing values')
    return rows


def window(data, indices, columns=()):
    rows = select(data, indices, columns)
    text = pack(rows)
    require(unpack(text) == rows, 'lossy window')
    require(len(text.encode()) <= PAGE_BYTES, 'view too large; request fewer probes or checkpoints')
    return text
