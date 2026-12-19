"""Subscriber arrival capacity stress on admitted native top-of-book states.

This is a conservative no-replenishment-per-observed-event allocation scenario,
not a market-impact model, queue simulation, actual fill or capacity forecast.
It does not assume a future quote is independent of hypothetical follower flow.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from .apex_futures import ROOTS, Plan, identifier, integer
from .apex_native import NS, NativeAdmission, NativePolicy, Segment, Snapshot
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class CohortArrival:
    name: str
    delay_ns: int
    accounts: int
    contracts_per_account: int

    def __post_init__(self) -> None:
        identifier(self.name)
        integer(self.delay_ns, 0, 120_000*NS)
        integer(self.accounts, 1, 100_000)
        integer(self.contracts_per_account, 1, 100)


@dataclass(frozen=True, slots=True)
class CapacityPolicy:
    size: str
    accessible_bps: int
    stress_ticks: int
    max_wait_ns: int

    def __post_init__(self) -> None:
        if self.size not in ("MICRO", "MINI"):
            raise ValueError("size")
        integer(self.accessible_bps, 1, 10_000)
        integer(self.stress_ticks, 0, 100)
        integer(self.max_wait_ns, 1, 60_000*NS)


@dataclass(frozen=True, slots=True)
class ArrivalResult:
    signal: str
    cohort: str
    symbol: str | None
    decision_ns: int
    requested_accounts: int
    allocated_accounts: int | None
    quote_ns: int | None
    visible_contracts: int | None
    prior_allocated_contracts: int | None
    price_ticks: int | None
    state: str


@dataclass(frozen=True, slots=True)
class CapacityReport:
    plan_sha256: str
    admission_sha256: str
    policy_sha256: str
    results: tuple[ArrivalResult, ...]
    requested_accounts: int
    allocated_accounts: int
    unknown_accounts: int
    report_sha256: str
    authority: str = "ILLUSTRATIVE_RESEARCH_ONLY"
    verifies_real_capacity: bool = False
    authorizes_orders: bool = False


@dataclass(frozen=True, slots=True)
class _Book:
    segment: Segment
    quotes: tuple[Snapshot, ...]
    clocks: tuple[int, ...]


def capacity_stress(plan: Plan, admission: NativeAdmission, native: NativePolicy,
                    cohorts: tuple[CohortArrival, ...], policy: CapacityPolicy) -> CapacityReport:
    bind = (admission.contract_sha256, admission.records_sha256, admission.review_sha256,
            admission.audits)
    if (admission.contract_sha256 != stable_hash(plan.contracts)
            or admission.report_sha256 != stable_hash(("apex-native-admission-v1", bind))):
        raise ValueError("admission binding")
    if (not 1 <= len(cohorts) <= 32 or len({c.name for c in cohorts}) != len(cohorts)
            or len(cohorts)*len(plan.signals) > 50_000):
        raise ValueError("capacity cohort bound")
    by_symbol: dict[str, list[_Book]] = {}
    for audit in admission.audits:
        if not audit.blockers and audit.snapshots:
            by_symbol.setdefault(audit.segment.symbol, []).append(_Book(
                audit.segment, audit.snapshots,
                tuple(q.recv_ns+native.modeled_capture_lag_ns for q in audit.snapshots)))
    # Independent cohort identity is not interchangeable with independent
    # trade intent: all arrivals compete across both signals and cohorts.
    arrivals = sorted(((s.received_ms*NS+c.delay_ns, s.identity, c.name, s, c)
                       for s in plan.signals for c in cohorts), key=lambda a: a[:3])
    results: list[ArrivalResult] = []
    candidates: dict[tuple[str, int, int], list[tuple[int, Snapshot, int]]] = {}
    # First evaluate eligibility; then allocate in quote-time/decision order.
    # This prevents a later input signal from consuming historical liquidity.
    for decision, _, _, s, cohort in arrivals:
        root = ROOTS[s.underlying][int(policy.size == "MICRO")]
        end = min(decision+policy.max_wait_ns, s.received_ms*NS+plan.horizon_ms*NS-1)
        contracts = [c for c in plan.contracts if c.root == root
                     and c.start_ms*NS <= decision <= end < c.end_ms*NS]
        symbol = contracts[0].symbol if len(contracts) == 1 else None
        prefix = (s.identity, cohort.name, symbol, decision, cohort.accounts)
        index = len(results)
        row = ArrivalResult(*prefix, None, None, None, None, None, "UNKNOWN")
        results.append(row)
        if s.kind != "DIRECTIONAL" or symbol is None:
            continue
        books = [b for b in by_symbol.get(symbol, [])
                 if b.segment.start_ns+native.modeled_capture_lag_ns <= decision
                 and end < b.segment.end_ns+native.modeled_capture_lag_ns]
        if len(books) != 1:
            continue
        b = books[0]
        # First subsequent observed event only. No searching deeper into
        # the tape for more favorable prices or retroactive capacity.
        i = bisect_right(b.clocks, decision)
        if i >= len(b.clocks):
            continue
        q, clock = b.quotes[i], b.clocks[i]
        if (clock > end or q.event_ns <= decision or clock-q.event_ns > native.max_quote_age_ns
                or q.bid <= policy.stress_ticks):
            continue
        candidates.setdefault((symbol, clock, s.side), []).append((index, q,
                                                                   cohort.contracts_per_account))
    for (_, clock, side), group in sorted(candidates.items()):
        q = group[0][1]
        visible = q.ask_size if side == 1 else q.bid_size
        accessible = visible*policy.accessible_bps//10_000
        consumed = 0
        for index, quote, quantity in group:
            r = results[index]
            if quote != q:
                raise ValueError("ambiguous capacity event")
            # Whole-account allocation only; deterministic lexicographic ties
            # are a scenario, not assumed actual subscriber priority.
            allocated = min(r.requested_accounts, (accessible-consumed)//quantity)
            results[index] = ArrivalResult(
                r.signal, r.cohort, r.symbol, r.decision_ns, r.requested_accounts,
                allocated, clock, visible, consumed, q.price(side, policy.stress_ticks),
                "ALL_DISPLAYED_SCENARIO" if allocated == r.requested_accounts
                else "DISPLAYED_CAPACITY_SHORTFALL")
            consumed += allocated*quantity
    rows = tuple(results)
    material = (stable_hash(plan), admission.report_sha256, stable_hash((native, cohorts, policy)),
                rows, sum(r.requested_accounts for r in rows),
                sum(r.allocated_accounts or 0 for r in rows),
                sum(r.requested_accounts for r in rows if r.allocated_accounts is None))
    return CapacityReport(*material, stable_hash(("apex-crowding-v1", material)))
