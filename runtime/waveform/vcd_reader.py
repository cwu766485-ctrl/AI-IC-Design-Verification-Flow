"""Stream VCD tokens with explicit signal projection and bounded time windows."""
import hashlib
from pathlib import Path

from runtime.waveform.waveform_index import Signal, WaveformIndex

UNIT_FS = {"fs": 1, "ps": 1000, "ns": 1000000, "us": 1000000000,
           "ms": 1000000000000, "s": 1000000000000000}


def bits(value, width):
    if isinstance(value, int):
        return format(value, f"0{width}b")[-width:]
    value = str(value).lower()
    if not value or any(c not in "01xz" for c in value):
        raise ValueError("unsupported VCD value")
    pad = value[0] if value[0] in "xz" else "0"
    return value.rjust(width, pad)[-width:]


def read_vcd(path, *, signals=None, start_fs=0, end_fs=None, allow_missing=False):
    from vcd.reader import tokenize
    if start_fs < 0 or (end_fs is not None and end_fs < start_fs):
        raise ValueError("invalid VCD bounds")
    path = Path(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    scopes, declarations, widths, changes = [], {}, {}, {}
    codes = set()
    line_spans = {}
    scale = None
    time = 0
    observed_end = 0

    def record(code, value, span):
        if code not in codes:
            return
        times, values = changes.setdefault(code, ([], []))
        spans = line_spans.setdefault(code, [])
        if time < start_fs:
            if times:
                times[0], values[0], spans[0] = time, value, span
            else:
                times.append(time)
                values.append(value)
                spans.append(span)
        elif not values or values[-1] != value:
            times.append(time)
            values.append(value)
            spans.append(span)

    with path.open("rb") as stream:
        for token in tokenize(stream):
            kind, data = token.kind.name, token.data
            if kind == "TIMESCALE":
                magnitude, unit = str(data).split()
                scale = int(magnitude) * UNIT_FS[unit]
            elif kind == "SCOPE":
                scopes.append(data.ident)
            elif kind == "UPSCOPE":
                scopes.pop()
            elif kind == "VAR":
                if data.type_.value in {"real", "realtime", "string"}:
                    continue
                name = ".".join([*scopes, data.reference])
                if isinstance(data.bit_index, int):
                    name += f"[{data.bit_index}]"
                if name in declarations and declarations[name].code != data.id_code:
                    raise ValueError(f"ambiguous VCD signal {name}")
                bound = data.bit_index
                bounds = (bound, bound) if isinstance(bound, int) else bound
                declarations[name] = Signal(data.id_code, data.size, bounds)
                widths[data.id_code] = data.size
            elif kind == "ENDDEFINITIONS":
                if scale is None:
                    raise ValueError("VCD timescale missing")
                if signals is None:
                    codes = set(widths)
                else:
                    access = WaveformIndex(declarations, {}, scale, 0, 0, "")
                    for name in signals:
                        try:
                            codes.add(access._access(name)[0].code)
                        except KeyError:
                            if not allow_missing:
                                raise
            elif kind == "CHANGE_TIME":
                if scale is None:
                    raise ValueError("VCD timescale missing")
                next_time = data * scale
                if next_time < time:
                    raise ValueError("decreasing VCD time")
                if end_fs is not None and next_time > end_fs:
                    observed_end = end_fs
                    break
                time = observed_end = next_time
            elif kind in {"CHANGE_SCALAR", "CHANGE_VECTOR"} and data.id_code in codes:
                record(data.id_code, bits(data.value, widths[data.id_code]),
                       (token.span.start.line, max(token.span.start.line, token.span.end.line - (token.span.end.column == 1))))
            elif kind == "DUMPOFF":
                for code in codes:
                    record(code, "x" * widths[code], (token.span.start.line, token.span.start.line))
    if scale is None:
        raise ValueError("VCD timescale missing")
    if observed_end < start_fs:
        raise ValueError("window begins beyond capture")
    selected = {name: signal for name, signal in declarations.items() if signal.code in codes}
    return WaveformIndex(selected, changes, scale, start_fs, observed_end, digest.hexdigest(), line_spans)
