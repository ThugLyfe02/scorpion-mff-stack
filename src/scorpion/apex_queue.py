"""Passive-entry queue sensitivity, not a simulated fill or queue reconstruction."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from .apex_frontier import Book, _snapshot, index_tape
from .apex_futures import ROOTS, Plan, Quote, identifier, integer, resolve
from .provenance import stable_hash

_MAX = 4_102_444_800_000


@dataclass(frozen=True, slots=True)
class TradeCoverage:
    symbol: str
    start_ms: int
    end_ms: int
    count: int

    def __post_init__(self) -> None:
        identifier(self.symbol)
        integer(self.start_ms, 1, _MAX-1)
        integer(self.end_ms, self.start_ms+1, _MAX)
        integer(self.count, 0, 500_000)


@dataclass(frozen=True, slots=True)
class TradePrint:
    symbol: str
    sequence: int
    event_ms: int
    received_ms: int
    ticks: int
    quantity: int
    aggressor: int

    def __post_init__(self) -> None:
        identifier(self.symbol)
        integer(self.sequence, 1, 500_000)
        integer(self.event_ms, 1, _MAX)
        integer(self.received_ms, self.event_ms, _MAX)
        integer(self.ticks, 1, 10_000_000)
        integer(self.quantity, 1, 1_000_000)
        if type(self.aggressor) is not int or self.aggressor not in (-1, 1):
            raise ValueError("known aggressor required")


@dataclass(frozen=True, slots=True)
class QueuePolicy:
    delay_ms: int
    wait_ms: int
    insertion_latency_ms: int

    def __post_init__(self) -> None:
        integer(self.delay_ms, 0, 120_000)
        integer(self.wait_ms, 1, 60_000)
        integer(self.insertion_latency_ms, 1, 60_000)


@dataclass(frozen=True, slots=True)
class QueueRow:
    signal: str
    root: str
    symbol: str | None
    state: str
    limit_ticks: int | None
    displayed_ahead: int | None
    required_quantity: int | None
    observed_opposing_volume: int | None
    front_scenario_quantity: int | None
    tail_scenario_quantity: int | None


@dataclass(frozen=True, slots=True)
class QueueReport:
    plan_sha256: str
    tape_sha256: str
    trade_ledger_sha256: str
    policy_sha256: str
    rows: tuple[QueueRow, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    verifies_trade_coverage: bool = False
    establishes_fill_probability: bool = False
    authorizes_orders: bool = False


def analyze_queue(plan: Plan, tape: tuple[Quote, ...], coverage: tuple[TradeCoverage, ...],
                  prints: tuple[TradePrint, ...], policy: QueuePolicy) -> QueueReport:
    """Compare front and displayed-tail FIFO *scenarios* at a stationary BBO.

    Never infer execution from touches or disappearing size. No hidden liquidity,
    modifications, order acknowledgments, matching algorithm or actual queue
    is known. Coverage is a declared, locally enumerated print roster.
    """
    if policy.delay_ms not in plan.delays_ms or len(prints) > 500_000:
        raise ValueError("queue grid or bound")
    registry = {c.symbol: c for c in plan.contracts}
    declared = {c.symbol: c for c in coverage}
    if len(declared) != len(coverage) or not set(declared) <= set(registry):
        raise ValueError("queue coverage identity")
    groups: dict[str, list[TradePrint]] = {s: [] for s in declared}
    for declared_symbol, declaration in declared.items():
        contract = registry[declared_symbol]
        if not contract.start_ms <= declaration.start_ms < declaration.end_ms <= contract.end_ms:
            raise ValueError("coverage outside contract")
    for p in prints:
        if p.symbol not in groups:
            raise ValueError("undeclared trade")
        declaration = declared[p.symbol]
        bucket = groups[p.symbol]
        if (p.sequence != len(bucket)+1
                or not declaration.start_ms <= p.event_ms <= p.received_ms < declaration.end_ms
                or (bucket and (p.event_ms < bucket[-1].event_ms
                                or p.received_ms < bucket[-1].received_ms))):
            raise ValueError("trade sequence or clock")
        bucket.append(p)
    if any(len(groups[s]) != c.count for s, c in declared.items()):
        raise ValueError("incomplete declared sequence")
    books = index_tape(plan, tape)
    clocks = {s: tuple(p.received_ms for p in rows) for s, rows in groups.items()}
    rows: list[QueueRow] = []
    empty = Book((), ())
    work = 0
    for s in plan.signals:
        decision = s.received_ms+policy.delay_ms
        insertion = decision+policy.insertion_latency_ms
        end = insertion+policy.wait_ms
        pair = resolve(plan, s, policy.delay_ms)
        for root in ROOTS[s.underlying]:
            c = next((x for x in pair or () if x.root == root), None)
            symbol = c.symbol if c else None
            state = "OUT_OF_SCOPE" if s.kind != "DIRECTIONAL" else "QUEUE_UNKNOWN"
            if (s.kind == "DIRECTIONAL" and c is not None
                    and end < min(c.end_ms, s.received_ms+plan.horizon_ms)
                    and c.symbol in declared):
                cov = declared[c.symbol]
                book = books.get(c.symbol, empty)
                # Require the price not to change even during insertion latency.
                q = _snapshot(book, decision, plan, c, 0)
                anchor = _snapshot(book, insertion, plan, c, 0)
                if (q is not None and anchor is not None
                        and cov.start_ms <= decision and end < cov.end_ms):
                    limit = q.bid if s.side == 1 else q.ask
                    lo, hi = book.after(q.received_ms), book.after(end)
                    path = book.quotes[lo:hi]
                    work += len(path)
                    if work > 4_000_000:
                        raise ValueError("queue work bound")
                    old = q.received_ms
                    valid = True
                    for item in path:
                        if (item.received_ms-old > plan.max_gap_ms
                                or item.received_ms-item.event_ms > plan.max_age_ms
                                or (item.bid if s.side == 1 else item.ask) != limit):
                            valid = False
                            break
                        old = item.received_ms
                    tail = path[-1] if path else q
                    if (valid and end-old <= plan.max_gap_ms
                            and end-tail.event_ms <= plan.max_age_ms
                            and anchor.received_ms < insertion):
                        # Ambiguous insertion-time events are not credited.
                        # No credit for cancellations or at-price prints before arrival.
                        ticks = clocks[c.symbol]
                        start, stop = bisect_right(ticks, insertion), bisect_right(ticks, end)
                        work += stop-start
                        if work > 4_000_000:
                            raise ValueError("queue work bound")
                        volume = sum(p.quantity for p in groups[c.symbol][start:stop]
                                     if p.event_ms > insertion and p.received_ms < end
                                     and p.ticks == limit and p.aggressor == -s.side)
                        ahead = anchor.bid_size if s.side == 1 else anchor.ask_size
                        rows.append(QueueRow(s.identity, root, c.symbol, "VOLUME_SCENARIOS",
                                             limit, ahead, c.quantity, volume,
                                             min(c.quantity, volume),
                                             min(c.quantity, max(0, volume-ahead))))
                        continue
            rows.append(QueueRow(s.identity, root, symbol, state, None, None, None,
                                 None, None, None))
    material = (stable_hash(plan), stable_hash(tape), stable_hash((coverage, prints)),
                stable_hash(policy), tuple(rows))
    return QueueReport(*material, stable_hash(("apex-queue-v1", material)))
