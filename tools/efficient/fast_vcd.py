"""A projection fast path for the line-oriented subset of binary VCD.

Declarations still go through pyvcd. In the body we validate every token but
only decode and index selected ids. Unsupported syntax replays the entire
input through the original parser, preserving its diagnostics and bounds.
"""
import hashlib
from pathlib import Path
import re

from runtime.waveform.vcd_reader import UNIT_FS, bits, read_vcd as _reference
from runtime.waveform.waveform_index import Signal, WaveformIndex


class _Fallback(Exception):
    pass


# VCD id codes can contain any printable ASCII, including '$' and '#'.
_CHANGE = re.compile(rb"([01xXzZ])([!-~]+)|[bB]([01xXzZ]+)[ \t\r\v\f]+([!-~]+)")
_TIME = re.compile(rb"#[0-9]+")
_DIRECTIVES = {b"$dumpvars", b"$dumpall", b"$dumpon", b"$dumpoff", b"$end"}


def _header(stream):
    from vcd.reader import tokenize

    scopes, declarations, widths = [], {}, {}
    scale = None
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
            bound = data.bit_index
            if isinstance(bound, int):
                name += f"[{bound}]"
                bound = (bound, bound)
            if name in declarations and declarations[name].code != data.id_code:
                raise ValueError(f"ambiguous VCD signal {name}")
            declarations[name] = Signal(data.id_code, data.size, bound)
            widths[data.id_code] = data.size
        elif kind == "ENDDEFINITIONS":
            if scale is None:
                raise ValueError("VCD timescale missing")
            # tokenize() buffers beyond $end. Resume only at an unambiguous
            # line boundary, even if the header itself spans multiple lines.
            stream.seek(0)
            end = token.span.end
            for _ in range(end.line):
                last = stream.readline()
            offset = end.column - int(end.line > 1)
            if last[offset - 4:offset] != b"$end" or last[offset:].strip():
                raise _Fallback
            return declarations, widths, scale, end.line
        elif kind not in {"DATE", "VERSION", "COMMENT", "ATTRBEGIN", "ATTREND"}:
            raise _Fallback
    raise _Fallback


def _project(stream, signals, start_fs, end_fs, allow_missing, digest):
    declarations, widths, scale, header_lines = _header(stream)
    if signals is None:
        codes = set(widths)
    else:
        access = WaveformIndex(declarations, {}, scale, 0, 0, "")
        codes = set()
        for name in signals:
            try:
                codes.add(access._access(name)[0].code)
            except KeyError:
                if not allow_missing:
                    raise
    by_id = {code.encode("ascii"): code for code in codes}
    changes, spans = {}, {}
    time = observed_end = 0

    def record(code, value, line):
        if code not in changes:
            changes[code] = ([], [])
            spans[code] = []
        times, values = changes[code]
        if time < start_fs and times:
            times[0], values[0], spans[code][0] = time, value, (line, line)
        elif not values or values[-1] != value:
            times.append(time)
            values.append(value)
            spans[code].append((line, line))

    for line_no, raw in enumerate(stream, header_lines + 1):
        line = raw.strip()
        if not line:
            continue
        if line[0] == 35:  # '#'
            if not _TIME.fullmatch(line):
                raise _Fallback
            next_time = int(line[1:]) * scale
            if next_time < time:
                raise ValueError("decreasing VCD time")
            if end_fs is not None and next_time > end_fs:
                observed_end = end_fs
                break
            time = observed_end = next_time
            continue
        if line[0] == 36:  # '$'
            if line not in _DIRECTIVES:
                raise _Fallback
            if line == b"$dumpoff":
                for code in codes:
                    record(code, "x" * widths[code], line_no)
            continue
        match = _CHANGE.fullmatch(line)
        if not match:
            raise _Fallback
        code = by_id.get(match[2] or match[4])
        if code is not None:
            value = match[1] or match[3]
            # pyvcd converts known vectors to integers before width extension.
            if match[3] and value.isdigit():
                value = int(value, 2)
            else:
                value = value.decode("ascii")
            record(code, bits(value, widths[code]), line_no)
    if observed_end < start_fs:
        raise ValueError("window begins beyond capture")
    selected = {name: sig for name, sig in declarations.items() if sig.code in codes}
    return WaveformIndex(selected, changes, scale, start_fs, observed_end, digest, spans)


def read_vcd(path, *, signals=None, start_fs=0, end_fs=None, allow_missing=False):
    if start_fs < 0 or (end_fs is not None and end_fs < start_fs):
        raise ValueError("invalid VCD bounds")
    # A one-shot projection iterator must also work after a late fallback.
    signals = None if signals is None else tuple(signals)
    with Path(path).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        stream.seek(0)
        try:
            return _project(stream, signals, start_fs, end_fs, allow_missing, digest)
        except _Fallback:
            pass
    return _reference(path, signals=signals, start_fs=start_fs, end_fs=end_fs,
                      allow_missing=allow_missing)
