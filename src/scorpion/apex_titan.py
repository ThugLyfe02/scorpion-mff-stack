"""Concurrent marked-equity stress laboratory over fixed-horizon replay.

No broker, portfolio optimizer, firm-rule verification or order authority.
Same-receipt-time updates are evaluated as a group; unobserved intragroup and
between-quote losses are not bounded. Every amount ending in 2 is twice cents.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass

from .apex_echo import _validate
from .apex_frontier import FrontierReport, index_tape
from .apex_futures import ROOTS, TICK_CENTS, Contract, Plan, Quote, integer
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class TitanPolicy:
    size: str
    arm: str
    delay_ms: int
    stress_ticks: int
    loss_cents: int
    trailing_marked: bool
    max_concurrent: int

    def __post_init__(self) -> None:
        if self.size not in ("MINI", "MICRO") or self.arm not in (
            "IMMEDIATE", "DISPLACEMENT_GATE", "RETRACE"
        ):
            raise ValueError("portfolio arm")
        integer(self.delay_ms, 0, 120_000)
        integer(self.stress_ticks, 0, 100)
        integer(self.loss_cents, 1, 100_000_000)
        integer(self.max_concurrent, 1, 2000)
        if type(self.trailing_marked) is not bool:
            raise ValueError("trailing flag")


@dataclass(frozen=True, slots=True)
class Position:
    signal: str
    contract: Contract
    side: int
    entry: Quote
    exit: Quote
    net2: int


@dataclass(frozen=True, slots=True)
class Mark:
    received_ms: int
    active: int
    closed2: int
    marked2: int
    peak2: int
    floor2: int


@dataclass(frozen=True, slots=True)
class TitanReport:
    frontier_sha256: str
    policy_sha256: str
    eligible: int
    abstained: int
    unknown: int
    modeled_positions: int
    status: str
    first_breach_ms: int | None
    max_active: int
    worst_drawdown2: int | None
    final_closed2: int | None
    marks: tuple[Mark, ...]
    report_sha256: str
    authority: str = "ILLUSTRATIVE_RESEARCH_ONLY"
    authorizes_orders: bool = False
    verifies_prop_firm_rules: bool = False


def _roundtrip_mark(p: Position, q: Quote, stress: int) -> int:
    unit = TICK_CENTS[p.contract.root]*p.contract.quantity
    return (2*p.side*(q.price(-p.side, stress)-p.entry.price(p.side, stress))*unit
            -4*p.contract.fee_cents*p.contract.quantity)


def analyze_titan(plan: Plan, tape: tuple[Quote, ...], report: FrontierReport,
                  policy: TitanPolicy) -> TitanReport:
    if policy.delay_ms not in plan.delays_ms or policy.stress_ticks not in plan.stress_ticks:
        raise ValueError("portfolio grid mismatch")
    if report.tape_sha256 != stable_hash(tape):
        raise ValueError("portfolio tape mismatch")
    lookup = _validate(plan, report)
    books = index_tape(plan, tape)
    contracts = {c.symbol: c for c in plan.contracts}
    positions: list[Position] = []
    eligible = abstained = unknown = 0
    for s in plan.signals:
        if s.kind != "DIRECTIONAL":
            continue
        eligible += 1
        root = ROOTS[s.underlying][int(policy.size == "MICRO")]
        row = lookup[(s.identity, root, policy.delay_ms, policy.stress_ticks, policy.arm)]
        if row.status == "ABSTAIN":
            abstained += 1
            continue
        if (row.status != "MODELED" or row.symbol is None or row.symbol not in books
                or row.entry_ms is None
                or row.exit_ms is None or row.economics is None):
            unknown += 1
            continue
        c = contracts[row.symbol]
        b = books[row.symbol]
        i, j = bisect_left(b.clocks, row.entry_ms), bisect_left(b.clocks, row.exit_ms)
        if (i >= j or j >= len(b.quotes) or b.clocks[i] != row.entry_ms
                or b.clocks[j] != row.exit_ms):
            raise ValueError("portfolio entry or exit evidence mismatch")
        pos = Position(s.identity, c, s.side, b.quotes[i], b.quotes[j], row.economics.net2)
        if _roundtrip_mark(pos, pos.exit, policy.stress_ticks) != pos.net2:
            raise ValueError("portfolio exact net mismatch")
        positions.append(pos)

    def finish(status: str, marks: tuple[Mark, ...], breach: int | None,
               maximum: int, drawdown: int | None, closed: int | None) -> TitanReport:
        material = (report.report_sha256, stable_hash(policy), eligible, abstained, unknown,
                    len(positions), status, breach, maximum, drawdown, closed, marks)
        return TitanReport(*material, stable_hash(("apex-titan-v1", material)))

    if unknown:
        return finish("ROSTER_UNKNOWN", (), None, 0, None, None)
    if not positions:
        return finish("NO_MODELED_POSITIONS", (), None, 0, None, 0)
    # Build the union of relevant quote times, never silently skip mark updates.
    schedule: set[int] = set()
    entries: dict[int, list[Position]] = defaultdict(list)
    exits: dict[int, list[Position]] = defaultdict(list)
    work = 0
    for p in positions:
        entries[p.entry.received_ms].append(p)
        exits[p.exit.received_ms].append(p)
        book = books[p.contract.symbol]
        lo, hi = bisect_left(book.clocks, p.entry.received_ms), book.after(p.exit.received_ms)
        work += hi-lo
        if work > 2_000_000:
            raise ValueError("portfolio mark work bound")
        schedule.update(book.clocks[lo:hi])
    if len(schedule) > 100_000:
        raise ValueError("portfolio mark roster bound")
    active: dict[str, Position] = {}
    marks: list[Mark] = []
    closed = peak = max_active = worst = 0
    breach = None
    for now in sorted(schedule):
        # Count all simultaneous entry/exit order demand by side; independent
        # single-position fills may not reuse the same displayed quantity.
        flow: dict[tuple[str, int], int] = defaultdict(int)
        for p in exits.get(now, ()):
            flow[(p.contract.symbol, -p.side)] += p.contract.quantity
        for p in entries.get(now, ()):
            flow[(p.contract.symbol, p.side)] += p.contract.quantity
        for (symbol, side), qty in flow.items():
            book = books[symbol]
            i = bisect_left(book.clocks, now)
            if i >= len(book.quotes) or book.clocks[i] != now:
                raise ValueError("portfolio event quote missing")
            if not book.quotes[i].executable(side, qty):
                return finish("EXECUTION_CAPACITY_UNKNOWN", tuple(marks), breach,
                              max_active, worst, None)
        for p in exits.get(now, ()):
            if active.pop(p.signal, None) is None:
                raise ValueError("exit without active position")
            closed += p.net2
        for p in entries.get(now, ()):
            if p.signal in active:
                raise ValueError("duplicate active position")
            active[p.signal] = p
        max_active = max(max_active, len(active))
        if len(active) > policy.max_concurrent:
            return finish("CONCURRENT_LIMIT_EXCEEDED", tuple(marks), breach, max_active,
                          worst, None)
        mark = closed
        gross: dict[tuple[str, int], int] = defaultdict(int)
        snapshots: dict[str, Quote] = {}
        work += len(active)
        if work > 8_000_000:
            raise ValueError("portfolio aggregation work bound")
        for p in active.values():
            symbol = p.contract.symbol
            book = books[symbol]
            j = book.after(now)-1
            if j < 0:
                return finish("MARK_UNKNOWN", tuple(marks), breach, max_active, worst, None)
            q = book.quotes[j]
            if now-q.event_ms > plan.max_age_ms or q.bid <= policy.stress_ticks:
                return finish("MARK_UNKNOWN", tuple(marks), breach, max_active, worst, None)
            snapshots[symbol] = q
            gross[(symbol, -p.side)] += p.contract.quantity
            mark += _roundtrip_mark(p, q, policy.stress_ticks)
        # Closing orders and hypothetical liquidation marks at this timestamp
        # cannot reuse the same displayed side. Include executed flow demand.
        for (symbol, side), qty in gross.items():
            if not snapshots[symbol].executable(side, qty+flow.get((symbol, side), 0)):
                return finish("MARK_CAPACITY_UNKNOWN", tuple(marks), breach,
                              max_active, worst, None)
        peak = max(peak, mark)
        worst = max(worst, peak-mark)
        floor = (peak if policy.trailing_marked else 0)-2*policy.loss_cents
        if mark <= floor and breach is None:
            breach = now
        marks.append(Mark(now, len(active), closed, mark, peak, floor))
    if active:
        raise ValueError("unfinished portfolio")
    return finish("MODELED_BREACH" if breach is not None else "NO_OBSERVED_BREACH",
                  tuple(marks), breach, max_active, worst, closed)
