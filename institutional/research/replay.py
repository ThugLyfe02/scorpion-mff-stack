"""Causal multi-instrument replay with quote withdrawals, gaps and correction lineage."""
from __future__ import annotations

from dataclasses import dataclass
from .contracts import Quote, integer, NS_MAX


@dataclass(frozen=True)
class Book:
    quote: Quote | None
    reason: str


class Replay:
    def __init__(self, rows):
        self.rows = tuple(rows)
        self.index = 0
        self.clock = 0
        self.book = {}
        self.gaps = set()
        self.last_event = {}
        if any(row.ordinal != index + 1 for index, row in enumerate(self.rows)):
            raise ValueError("replay requires contiguous normalized ordinals")
        if any(a.available_ns > b.available_ns for a, b in zip(self.rows, self.rows[1:])):
            raise ValueError("replay availability regression")

    def advance(self, cutoff):
        integer(cutoff, self.clock, NS_MAX)
        while self.index < len(self.rows) and self.rows[self.index].available_ns <= cutoff:
            row = self.rows[self.index]
            self.index += 1
            stream = row.stream
            if row.kind == "GAP":
                # Latch permanently for this capture; a subsequent quote does not prove
                # an unobserved sequence gap has been reconciled.
                self.gaps.add(stream)
                self.book[stream] = Book(None, "explicit-gap")
            elif row.kind == "WITHDRAW":
                self.book[stream] = Book(None, "withdrawn")
            elif row.kind in {"QUOTE", "CORRECTION"} and stream not in self.gaps:
                if row.event_ns < self.last_event.get(stream, 0):
                    self.book[stream] = Book(None, "event-clock-regression")
                    self.gaps.add(stream)
                else:
                    self.last_event[stream] = row.event_ns
                    self.book[stream] = Book(row, "available")
        self.clock = cutoff
        return self.index

    def quote(self, stream, *, max_age_ns):
        integer(max_age_ns, 1, NS_MAX)
        book = self.book.get(stream, Book(None, "unobserved"))
        if book.quote is None:
            return book
        if self.clock - book.quote.event_ns > max_age_ns:
            return Book(None, "stale")
        return book

    def panel(self, streams, cutoffs, max_age_ns):
        for cutoff in cutoffs:
            self.advance(cutoff)
            yield cutoff, {stream: self.quote(stream, max_age_ns=max_age_ns) for stream in streams}


@dataclass(frozen=True)
class Fill:
    stream: tuple[int, int]
    side: str
    qty: int
    price_nano: int
    observation: str
    available_ns: int


def simulate_fill(replay, stream, side, qty, decision_ns, max_age_ns):
    """Only marketable top-of-book fixture fills at a strictly later available quote.

    No queue position, hidden liquidity, price improvement or real execution claim.
    """
    integer(qty, 1, 10**9)
    integer(decision_ns, 1, NS_MAX)
    if side not in {"BUY", "SELL"}:
        raise ValueError("invalid side")
    book = replay.quote(stream, max_age_ns=max_age_ns)
    q = book.quote
    if q is None or q.available_ns <= decision_ns or replay.clock <= decision_ns:
        return None
    size = q.ask_size if side == "BUY" else q.bid_size
    if size < qty:
        return None
    return Fill(stream, side, qty, q.ask_nano if side == "BUY" else q.bid_nano,
                q.proof, q.available_ns)
