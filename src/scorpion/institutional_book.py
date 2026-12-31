"""Bounded single-stream L3 replay, not a multicast parser or exchange queue guarantee.

Normalized messages must start from verified empty state or a separately built
snapshot. Contiguous sequence is for this normalized stream, not assumed to be
a venue's global sequence. Any fault permanently invalidates the replay.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .institutional_filings import MAX_NS, text_id
from .institutional_flow import MAX_PRICE, MAX_SIZE, symbol
from .market_intelligence_assets import integer

MAX_BOOK_EVENTS = 100_000
MAX_ORDERS = 20_000
MAX_LEVELS = 4096


@dataclass(frozen=True, slots=True)
class BookEvent:
    stream: str
    instrument: str
    sequence: int
    event_ns: int
    known_ns: int
    action: str
    order_id: str
    side: str
    price_nano: int
    quantity: int

    def __post_init__(self) -> None:
        symbol(self.stream)
        symbol(self.instrument)
        integer(self.sequence, 1, 2**63-1)
        integer(self.event_ns, 1, MAX_NS)
        integer(self.known_ns, self.event_ns, MAX_NS)
        if self.action not in ("RESET", "ADD", "EXECUTE", "CANCEL"):
            raise ValueError("unsupported normalized book action")
        if self.action == "RESET":
            if (self.order_id, self.side, self.price_nano, self.quantity) != ("", "", 0, 0):
                raise ValueError("reset payload")
        else:
            text_id(self.order_id, r"[A-Za-z0-9_.:-]{1,96}")
            if self.side not in ("BID", "ASK"):
                raise ValueError("book side")
            integer(self.price_nano, 1, MAX_PRICE)
            integer(self.quantity, 1, MAX_SIZE)


@dataclass(slots=True)
class Order:
    side: str
    price: int
    quantity: int


@dataclass(frozen=True, slots=True)
class Ghost:
    event_ns: int
    quantity: int


class Book:
    def __init__(self, *, stream: str, instrument: str, replenishment_ns: int) -> None:
        self.stream = symbol(stream)
        self.instrument = symbol(instrument)
        self.replenishment_ns = integer(replenishment_ns, 1, 1_000_000_000)
        self.orders: dict[str, Order] = {}
        self.levels: dict[tuple[str, int], OrderedDict[str, int]] = {}
        self.ghosts: dict[tuple[str, int], Ghost] = {}
        self.sequence = 0
        self.event_ns = 0
        self.known_ns = 0
        self.valid = True
        self.initialized = False
        self.replenishments = 0
        self.executed = 0
        self.cancelled = 0
        self.added = 0
        self.replenished_size = 0
        self.reset_count = 0

    def _apply(self, e: BookEvent) -> None:
        if (e.stream, e.instrument) != (self.stream, self.instrument) or (
            e.event_ns < self.event_ns or e.known_ns < self.known_ns
        ):
            raise ValueError("stream or temporal discontinuity")
        if self.initialized and e.sequence != self.sequence+1:
            raise ValueError("sequence discontinuity")
        if not self.initialized and e.action != "RESET":
            raise ValueError("initial reset required")
        if e.action == "RESET":
            self.orders.clear()
            self.levels.clear()
            self.ghosts.clear()
            self.initialized = True
            self.reset_count += 1
        else:
            key = (e.side, e.price_nano)
            if e.action == "ADD":
                if e.order_id in self.orders or len(self.orders) >= MAX_ORDERS:
                    raise ValueError("duplicate or capacity exceeded")
                if key not in self.levels and len(self.levels) >= MAX_LEVELS:
                    raise ValueError("level capacity")
                ghost = self.ghosts.pop(key, None)
                if (ghost is not None and e.event_ns-ghost.event_ns <= self.replenishment_ns
                        and e.quantity == ghost.quantity):
                    self.replenishments += 1
                    self.replenished_size += e.quantity
                self.orders[e.order_id] = Order(e.side, e.price_nano, e.quantity)
                self.levels.setdefault(key, OrderedDict())[e.order_id] = e.quantity
                self.added += e.quantity
            else:
                order = self.orders.get(e.order_id)
                if (order is None or (order.side, order.price) != key
                        or e.quantity > order.quantity):
                    raise ValueError("unknown order or over-reduction")
                level = self.levels[key]
                if e.action == "CANCEL":
                    self.cancelled += e.quantity
                    self.ghosts.pop(key, None)
                else:
                    self.executed += e.quantity
                    self.ghosts.pop(key, None)
                order.quantity -= e.quantity
                if order.quantity:
                    level[e.order_id] = order.quantity
                else:
                    del self.orders[e.order_id]
                    del level[e.order_id]
                    if e.action == "EXECUTE":
                        # Only after complete *visible* depletion; not recovered hidden reserve.
                        if len(self.ghosts) >= MAX_LEVELS:
                            # Deterministic bounded eviction; lost candidate is conservative.
                            self.ghosts.pop(next(iter(self.ghosts)))
                        self.ghosts[key] = Ghost(e.event_ns, e.quantity)
                    if not level:
                        del self.levels[key]
        self.sequence, self.event_ns, self.known_ns = e.sequence, e.event_ns, e.known_ns

    def apply(self, event: BookEvent) -> None:
        if not self.valid:
            raise ValueError("book previously invalidated")
        try:
            self._apply(event)
        except ValueError:
            self.valid = False
            raise

    def ahead(self, order_id: str) -> int:
        """Visible same-price normalized arrival queue; not guaranteed fill priority."""
        if not self.valid or order_id not in self.orders:
            raise ValueError("queue unavailable")
        order = self.orders[order_id]
        total = 0
        for identity, quantity in self.levels[(order.side, order.price)].items():
            if identity == order_id:
                return total
            total += quantity
        raise ValueError("queue integrity")

    def view(self, depth: int = 5) -> dict[str, Any]:
        integer(depth, 1, 10)
        if not self.valid or not self.initialized:
            raise ValueError("invalid book")
        bids = sorted((p for side, p in self.levels if side == "BID"), reverse=True)[:depth]
        asks = sorted(p for side, p in self.levels if side == "ASK")[:depth]
        bid = [(p, sum(self.levels[("BID", p)].values())) for p in bids]
        ask = [(p, sum(self.levels[("ASK", p)].values())) for p in asks]
        micro = None
        book_state = "INCOMPLETE"
        if bid and ask:
            if bid[0][0] < ask[0][0]:
                bp, bq = bid[0]
                ap, aq = ask[0]
                value = Fraction(bp*aq+ap*bq, bq+aq)
                micro = {"numerator": value.numerator, "denominator": value.denominator}
                book_state = "UNCROSSED"
            else:
                book_state = "LOCKED_OR_CROSSED"
        # Depth imbalance, not dynamic OFI. Explicit weighted visible depth.
        bid_weight = sum((Fraction(q, n) for n, (_, q) in enumerate(bid, 1)), Fraction())
        ask_weight = sum((Fraction(q, n) for n, (_, q) in enumerate(ask, 1)), Fraction())
        imbalance = None
        if book_state == "UNCROSSED" and bid_weight+ask_weight:
            ratio = (bid_weight-ask_weight)/(bid_weight+ask_weight)
            imbalance = {"numerator": ratio.numerator, "denominator": ratio.denominator}
        return {"stream": self.stream, "instrument": self.instrument, "sequence": self.sequence,
                "known_ns": self.known_ns, "book_state": book_state, "bid_levels": bid,
                "ask_levels": ask, "microprice_nano": micro, "weighted_depth_imbalance": imbalance,
                "orders": len(self.orders), "added_quantity": self.added,
                "executed_quantity": self.executed, "cancelled_quantity": self.cancelled,
                "same_size_replenishment_candidates": self.replenishments,
                "candidate_replenished_quantity": self.replenished_size,
                "reset_count": self.reset_count, "hidden_reserve_estimate": None,
                "queue_priority_verified": False, "identifies_counterparty": False}


def replay(events: tuple[BookEvent, ...], *, as_of_ns: int,
           replenishment_ns: int) -> list[dict[str, Any]]:
    integer(as_of_ns, 1, MAX_NS)
    if len(events) > MAX_BOOK_EVENTS:
        raise ValueError("book event bound")
    books: dict[tuple[str, str], Book] = {}
    failures: dict[tuple[str, str], str] = {}
    for e in events:
        if e.known_ns > as_of_ns:
            continue
        key = (e.stream, e.instrument)
        if key in failures:
            continue
        if key not in books:
            if len(books) >= 128:
                raise ValueError("book stream bound")
            books[key] = Book(stream=e.stream, instrument=e.instrument,
                              replenishment_ns=replenishment_ns)
        book = books[key]
        try:
            book.apply(e)
        except ValueError:
            failures[key] = "DISCONTINUITY_OR_INVALID_EVENT"
    return [{"stream": key[0], "instrument": key[1], "book_state": failures[key],
             "queue_priority_verified": False} if key in failures else book.view()
            for key, book in sorted(books.items())]
