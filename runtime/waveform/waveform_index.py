"""Indexed waveform values in integer femtoseconds."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Signal:
    code: str
    width: int
    bounds: tuple[int, int] | None


class WaveformIndex:
    def __init__(self, signals, changes, timescale_fs, start_fs, end_fs, sha256, line_spans=None):
        self.signals = signals
        self.changes = changes
        self.timescale_fs = timescale_fs
        self.start_fs = start_fs
        self.end_fs = end_fs
        self.sha256 = sha256
        self.line_spans = line_spans or {}

    def _access(self, name):
        if name in self.signals:
            return self.signals[name], None
        match = re.fullmatch(r"(.+)\[(-?\d+)(?::(-?\d+))?\]", name)
        if not match or match[1] not in self.signals:
            raise KeyError(name)
        signal = self.signals[match[1]]
        left, right = signal.bounds or (signal.width - 1, 0)
        requested = (int(match[2]), int(match[3] or match[2]))
        positions = range(requested[0], requested[1] + (1 if requested[1] >= requested[0] else -1),
                          1 if requested[1] >= requested[0] else -1)
        if any(not min(left, right) <= p <= max(left, right) for p in positions):
            raise KeyError(name)
        return signal, [abs(left - p) for p in positions]

    def _project(self, value, positions):
        return value if positions is None or value is None else "".join(value[p] for p in positions)

    def value(self, name, time_fs, *, before=False):
        if time_fs < self.start_fs or time_fs > self.end_fs:
            return None
        signal, positions = self._access(name)
        times, values = self.changes.get(signal.code, ([], []))
        index = (bisect_left if before else bisect_right)(times, time_fs) - 1
        return self._project(values[index], positions) if index >= 0 else None

    def transitions(self, name, start_fs=None, end_fs=None):
        start = self.start_fs if start_fs is None else max(self.start_fs, start_fs)
        end = self.end_fs if end_fs is None else min(self.end_fs, end_fs)
        signal, positions = self._access(name)
        times, values = self.changes.get(signal.code, ([], []))
        lo, hi = bisect_left(times, start), bisect_right(times, end)
        return [(time, self._project(value, positions))
                for time, value in zip(times[lo:hi], values[lo:hi])]

    def citation(self, name, time_fs, *, before=False):
        signal, _ = self._access(name)
        times, _ = self.changes.get(signal.code, ([], []))
        index = (bisect_left if before else bisect_right)(times, time_fs) - 1
        spans = self.line_spans.get(signal.code, [])
        return spans[index] if 0 <= index < len(spans) else None

    def window(self, names, start_fs, end_fs, *, max_changes=1000):
        if start_fs > end_fs or max_changes < 1:
            raise ValueError("invalid waveform window")
        rows = []
        truncated = False
        for name in names:
            available = max_changes - len(rows)
            if available <= 0:
                truncated = True
                break
            baseline = self.value(name, start_fs, before=True)
            changes = self.transitions(name, start_fs, end_fs)
            entries = [{"signal": name, "time_fs": start_fs, "value": baseline, "phase": "before"}]
            entries += [{"signal": name, "time_fs": time, "value": value, "phase": "settled"}
                        for time, value in changes]
            rows.extend(entries[:available])
            truncated |= len(entries) > available
        return {"waveform_sha256": self.sha256, "start_fs": start_fs, "end_fs": end_fs,
                "changes": rows, "truncated": truncated}
