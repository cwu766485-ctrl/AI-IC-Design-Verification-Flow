"""Evidence from a *complete* pre-NBA positive-edge log, one synchronous domain.

Roles (write strobes, addresses, reset polarity, tags) come from public interface
bindings. A selected write is the latest enabled event under that contract. A
memory read returns the value before a write on the same edge. Neither arbitrary
checker samples nor mere value changes are acceptable substitutes for this log.
"""
from dataclasses import dataclass

from tools.v14r2.spectrum import require


def unknown(reason):
    return dict(status='UNKNOWN', reason=reason)


def _handshake(valid, ready):
    if valid == 0 or ready == 0:
        return False
    return True if valid == ready == 1 else None


@dataclass(frozen=True)
class EdgeLog:
    clock: str
    reset: str
    widths: dict
    rows: tuple
    reset_level: int = 1

    def __post_init__(self):
        require(bool(self.rows) and self.reset_level in (0, 1)
                and self.clock != self.reset and self.widths.get(self.reset) == 1,
                'missing synchronous reset')
        require(all(type(w) is int and 0 < w <= 1024 for w in self.widths.values()), 'width')
        for n, (index, row) in enumerate(self.rows):
            require(index == n and type(index) is int and self.widths.keys() == row.keys(),
                    'incomplete edge log')
            require(all(v is None or type(v) is int and 0 <= v < 1 << self.widths[k]
                        for k, v in row.items()), 'out-of-range sample')

    def _check(self, at, *flags):
        require(type(at) is int and 0 <= at < len(self.rows), 'edge outside capture')
        require(all(self.widths.get(k) == 1 for k in flags), 'unbound control')

    def _reset(self, i):
        v = self.rows[i][1][self.reset]
        return None if v is None else v == self.reset_level

    def latest(self, at, *, enable, data, write_addr=None, read_addr=None,
               mask=None, bits=None):
        """Most recent eligible writes per selected bit, excluding the read edge."""
        self._check(at, enable)
        require(data in self.widths and (write_addr is None) == (read_addr is None),
                'unbound data/address')
        width = self.widths[data]
        require(mask is None or self.widths.get(mask) == width, 'need a bit mask')
        if write_addr is not None:
            require(write_addr in self.widths and self.widths.get(read_addr) == self.widths[write_addr],
                    'address width')
        need = (1 << width)-1 if bits is None else bits
        require(type(need) is int and 0 < need < 1 << width, 'requested bits')
        addr = self.rows[at][1].get(read_addr)
        if self._reset(at) is not False or (write_addr is not None and addr is None):
            return unknown('reset or ambiguous read address')
        sources, value = [], 0
        for i in range(at-1, -1, -1):
            row = self.rows[i][1]
            if self._reset(i) is not False:
                return unknown('reset boundary')
            if row[enable] == 0 or (write_addr is not None and row[write_addr] not in (None, addr)):
                continue
            selected = row[mask] if mask is not None else need
            if selected is not None and selected & need == 0:
                continue
            if (row[enable] is None or selected is None or row[data] is None or
                    write_addr is not None and row[write_addr] is None):
                return unknown('possible intervening write')
            take = selected & need
            value |= row[data] & take
            sources.append(dict(edge=i, bits=take))
            need &= ~take
            if not need:
                return dict(status='BOUND', at=at, address=addr, value=value, sources=sources)
        return unknown('no covering write')

    def transitions(self, at, *, state, limit=8):
        """Known state changes. Pre-edge values at i and i+1 bracket edge i."""
        self._check(at)
        require(state in self.widths and type(limit) is int and 1 <= limit <= 32, 'state query')
        if self._reset(at) is not False or self.rows[at][1][state] is None:
            return unknown('no known current state')
        events = []
        stop = 'capture'
        for i in range(at-1, -1, -1):
            if self._reset(i) is not False or self.rows[i][1][state] is None:
                stop = 'boundary'
                break
            a, b = (self.rows[k][1][state] for k in (i, i+1))
            if a != b:
                events.append(dict(edge=i, before=a, after=b))
                if len(events) == limit:
                    stop = 'limit'
                    break
        if not events:
            return unknown('no recorded transition')
        return dict(status='OBSERVED', events=events[::-1], stop=stop)

    def transaction(self, at, *, req, ack, valid, ready, request_id=None, response_id=None,
                    flush=None):
        """Map one accepted response to a prior request in FIFO or unique-ID order.

        Responses retire before new requests. Simultaneous reuse of a retired ID
        is legal. Combinational zero-latency bypass is intentionally unsupported.
        """
        self._check(at, req, ack, valid, ready, *(() if flush is None else (flush,)))
        tagged = request_id is not None
        require(tagged == (response_id is not None) and (not tagged or
                request_id in self.widths and self.widths[request_id] == self.widths.get(response_id)),
                'transaction IDs')
        pending = {}
        initialized = False
        for i, row in self.rows[:at+1]:
            reset = self._reset(i)
            cancel = row[flush] if flush is not None else 0
            if reset is not False or cancel != 0:
                initialized = reset is True or cancel == 1
                pending.clear()
                continue
            if not initialized:
                continue
            send = _handshake(row[req], row[ack])
            retire = _handshake(row[valid], row[ready])
            if retire is None:
                initialized = False
                continue
            if retire:
                key = row[response_id] if tagged else next(iter(pending), None)
                if key not in pending:
                    initialized = False
                    continue
                start = pending.pop(key)
                if i == at:
                    return dict(status='BOUND', accepted=start, retired=at, latency=at-start,
                                tag=key if tagged else None)
            if send is None:
                initialized = False
            elif send:
                key = row[request_id] if tagged else i
                if key is None or key in pending:
                    initialized = False
                else:
                    pending[key] = i
        return unknown('response absent, ambiguous or unmatched since reset')
