"""Map observed edges into independent clock-domain cycles."""
from bisect import bisect_left, bisect_right


class ClockMapper:
    def __init__(self, wave, domains, *, allow_missing=False):
        self.wave = wave
        self.domains = domains
        self.edges = {}
        self.uncertain = {}
        self.missing = set()
        for domain, config in domains.items():
            clock = config["signal"]
            edge = config.get("edge", "posedge")
            if edge not in {"posedge", "negedge"}:
                raise ValueError("unsupported clock edge")
            try:
                old = wave.value(clock, wave.start_fs, before=True)
                samples = wave.transitions(clock)
            except KeyError:
                if not allow_missing:
                    raise
                self.missing.add(domain)
                self.edges[domain] = []
                self.uncertain[domain] = []
                continue
            times, unknown = [], []
            for index, (time, value) in enumerate(samples):
                if (index and samples[index-1][0] == time) or (index+1 < len(samples) and samples[index+1][0] == time):
                    unknown.append(time)
                    old = value
                    continue
                if old in {"0", "1"} and value in {"0", "1"}:
                    if (old, value) == (("0", "1") if edge == "posedge" else ("1", "0")):
                        times.append(time)
                elif old != value and not (index == 0 and old is None and value in {"0", "1"}):
                    unknown.append(time)
                old = value
            self.edges[domain] = sorted(set(times))
            self.uncertain[domain] = unknown

    def cycle(self, domain, time_fs, *, before=False):
        if not self.wave.start_fs <= time_fs <= self.wave.end_fs:
            return None
        edges = self.edges[domain]
        count = (bisect_left if before else bisect_right)(edges, time_fs)
        if count == 0:
            return None
        return count + self.domains[domain].get("cycle_offset", 0)

    def last_edge(self, domain, time_fs, *, before=False):
        edges = self.edges[domain]
        i = (bisect_left if before else bisect_right)(edges, time_fs)
        return edges[i-1] if i else None

    def observation(self, domain, time_fs):
        return {"domain": domain, "cycle": self.cycle(domain, time_fs),
                "edge_time_fs": self.last_edge(domain, time_fs),
                "cycle_basis": "capture_relative_confirmed_edges",
                "uncertain_clock_transitions": len(self.uncertain[domain])}
