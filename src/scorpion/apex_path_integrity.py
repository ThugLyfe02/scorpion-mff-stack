"""Independent quote-led arithmetic and transition audit of completed native paths.

Unknown paths remain unknown. This checks modeled evidence, not exchange fills,
queue priority, intragap excursions or venue behavior.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from itertools import product

from .apex_futures import ROOTS, TICK_CENTS, Contract, Plan, Signal
from .apex_native import NS, NativeAdmission, NativePolicy, Segment, Snapshot
from .apex_runner_native import RunnerPath, RunnerPolicy, RunnerReport
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Book:
    segment: Segment
    clocks: tuple[int, ...]
    snapshots: tuple[Snapshot, ...]


@dataclass(frozen=True, slots=True)
class PathCheck:
    signal: str
    arm: str
    delay_ms: int
    stress_ticks: int
    status: str
    marks: int
    blockers: tuple[str, ...]
    maximum_observed_adverse_cents: int | None


@dataclass(frozen=True, slots=True)
class Integrity:
    runner_sha256: str
    capture_sha256: str
    cells: tuple[PathCheck, ...]
    verified: int
    unknown: int
    invalid: int
    status: str
    report_sha256: str
    authority: str = "MODELED_PATH_REVIEW_ONLY"
    verifies_actual_fills: bool = False
    authorizes_orders: bool = False


def _first(book: Book, when: int, limit: int) -> int | None:
    for i in range(bisect_right(book.clocks, when), len(book.clocks)):
        if book.clocks[i] > limit:
            break
        if book.snapshots[i].event_ns > when:
            return i
    return None


def _check(row: RunnerPath, s: Signal, contract: Contract, book: Book,
           plan: Plan, native: NativePolicy, policy: RunnerPolicy) -> tuple[str, ...]:
    issues: set[str] = set()
    start = s.received_ms*NS
    decision = start+row.delay_ms*NS
    horizon = start+plan.horizon_ms*NS
    entry = _first(book, decision, min(horizon-1, decision+native.max_decision_wait_ns))
    terminal = _first(book, horizon, horizon+native.max_decision_wait_ns)
    if (entry is None or terminal is None or entry >= terminal or not row.marks
            or len(row.marks) > terminal-entry+1):
        return ("ENTRY_OR_ENDPOINT_INVALID",)
    qty = policy.quantity
    unit = TICK_CENTS[contract.root]
    fee = contract.fee_cents
    entry_quote = book.snapshots[entry]
    entry_price = entry_quote.price(s.side, row.stress_ticks)
    entry_depth = entry_quote.ask_size if s.side == 1 else entry_quote.bid_size
    if entry_depth < qty:
        issues.add("INSUFFICIENT_ENTRY_DEPTH")
    realized = -qty*fee
    previous = book.clocks[entry]
    peak = stop = -policy.stop_ticks
    partial_done = False
    pending: tuple[int, int, str] | None = None
    for offset, m in enumerate(row.marks):
        i = entry+offset
        q, clock = book.snapshots[i], book.clocks[i]
        if m.ns != clock:
            issues.add("MARK_QUOTE_CLOCK_MISMATCH")
        if (clock-q.event_ns > native.max_quote_age_ns
                or clock-previous > native.max_quote_gap_ns
                or q.bid <= row.stress_ticks):
            issues.add("STALE_GAPPED_OR_INVALID_QUOTE")
        previous = clock
        depth = q.bid_size if s.side == 1 else q.ask_size
        if depth < qty:
            issues.add("INSUFFICIENT_EXIT_DEPTH")
        favorable = s.side*(q.price(-s.side, row.stress_ticks)-entry_price)
        event, executed = ("ENTRY", qty) if offset == 0 else ("MARK", 0)
        if pending is not None:
            trigger, amount, reason = pending
            if clock > trigger+native.max_decision_wait_ns:
                issues.add("EXIT_WAIT_EXCEEDED")
            if clock > trigger and q.event_ns > trigger:
                event, executed = reason, amount
                qty -= amount
                realized += amount*(favorable*unit-fee)
                partial_done |= reason == "PARTIAL"
                pending = None
        if i == terminal and qty:
            if pending is not None or executed:
                issues.add("AMBIGUOUS_ENDPOINT")
            else:
                event, executed = "HORIZON", qty
                realized += qty*(favorable*unit-fee)
                qty = 0
        expected = (event, executed, qty, realized, realized+qty*(favorable*unit-fee))
        if (m.event, m.executed_quantity, m.remaining, m.realized_cents,
                m.liquidation_cents) != expected:
            issues.add("TRANSITION_OR_CASH_MISMATCH")
        if not qty:
            if offset != len(row.marks)-1:
                issues.add("MARKS_AFTER_FLAT")
            break
        if pending is None:
            peak = max(peak, favorable)
            if partial_done and policy.runner_trail_ticks:
                stop = max(stop, peak-policy.runner_trail_ticks)
            if favorable <= stop:
                pending = (clock, qty, "STOP")
            elif not partial_done and policy.partial_quantity and favorable >= policy.target_ticks:
                pending = (clock, policy.partial_quantity, "PARTIAL")
    if qty or row.net_cents != realized:
        issues.add("UNFINISHED_OR_NET_MISMATCH")
    return tuple(sorted(issues))


def review(plan: Plan, admitted: NativeAdmission, native: NativePolicy,
           policies: tuple[RunnerPolicy, ...], size: str, report: RunnerReport) -> Integrity:
    am = (admitted.contract_sha256, admitted.records_sha256, admitted.review_sha256, admitted.audits)
    rm = (report.plan_sha256, report.admission_sha256, report.policy_sha256, report.paths)
    if (admitted.report_sha256 != stable_hash(("apex-native-admission-v1", am))
            or admitted.contract_sha256 != stable_hash(plan.contracts)
            or report.report_sha256 != stable_hash(("apex-native-runners-v1", rm))
            or report.plan_sha256 != stable_hash(plan)
            or report.admission_sha256 != admitted.report_sha256
            or report.policy_sha256 != stable_hash((native, policies, size))
            or size not in ("MICRO", "MINI")
            or not 1 <= len(policies) <= 32 or len({p.name for p in policies}) != len(policies)
            or len({p.quantity for p in policies}) != 1
            or any(p.quantity > (10 if size == "MICRO" else 1) for p in policies)):
        raise ValueError("path audit evidence or policy binding")
    if len(plan.signals)*len(policies)*len(plan.delays_ms)*len(plan.stress_ticks) > 50000:
        raise ValueError("path audit cell bound")
    keys = {(s.identity, p.name, d, t) for s, p, d, t in
            product(plan.signals, policies, plan.delays_ms, plan.stress_ticks)}
    indexed = {(r.signal, r.policy, r.delay_ms, r.stress_ticks): r for r in report.paths}
    if len(indexed) != len(report.paths) or set(indexed) != keys:
        raise ValueError("complete path roster required")
    signals = {s.identity: s for s in plan.signals}
    arms = {p.name: p for p in policies}
    books: dict[str, list[Book]] = {}
    for a in admitted.audits:
        if not a.blockers and a.snapshots:
            clocks = tuple(q.recv_ns+native.modeled_capture_lag_ns for q in a.snapshots)
            books.setdefault(a.segment.symbol, []).append(Book(a.segment, clocks, a.snapshots))
    cells: list[PathCheck] = []
    work = 0
    for row in report.paths:
        s = signals[row.signal]
        start = s.received_ms*NS
        end = start+plan.horizon_ms*NS+native.max_decision_wait_ns
        root = ROOTS[s.underlying][int(size == "MICRO")]
        contracts = [c for c in plan.contracts if c.root == root
                     and c.start_ms*NS <= start < end < c.end_ms*NS]
        expected_symbol = contracts[0].symbol if len(contracts) == 1 else None
        blockers: tuple[str, ...] = ()
        adverse = None
        if row.symbol != expected_symbol:
            blockers = ("CONTRACT_MISMATCH",)
        elif row.state != "MODELED":
            if row.net_cents is not None:
                blockers = ("UNKNOWN_PATH_CLAIMS_RETURN",)
        elif len(contracts) != 1 or s.kind != "DIRECTIONAL":
            blockers = ("DIRECTION_OR_CONTRACT_UNKNOWN",)
        else:
            candidates = [b for b in books.get(contracts[0].symbol, ())
                          if b.segment.start_ns+native.modeled_capture_lag_ns
                          <= start-native.max_quote_age_ns
                          and end < b.segment.end_ns+native.modeled_capture_lag_ns]
            if len(candidates) != 1:
                blockers = ("CAPTURE_WINDOW_UNKNOWN",)
            else:
                work += len(row.marks)+bisect_right(candidates[0].clocks, end)-bisect_right(
                    candidates[0].clocks, start)
                if work > 4_000_000:
                    raise ValueError("path audit work bound")
                blockers = _check(row, s, contracts[0], candidates[0], plan, native, arms[row.policy])
                if not blockers:
                    adverse = max(0, -min(m.liquidation_cents for m in row.marks))
        state = "INVALID" if blockers else "VERIFIED" if row.state == "MODELED" else "UNKNOWN"
        cells.append(PathCheck(row.signal, row.policy, row.delay_ms, row.stress_ticks, state,
                               len(row.marks), blockers, adverse))
    verified = sum(c.status == "VERIFIED" for c in cells)
    invalid = sum(c.status == "INVALID" for c in cells)
    values = (report.report_sha256, admitted.report_sha256, tuple(cells), verified,
              len(cells)-verified-invalid, invalid, "INVALID" if invalid else "REVIEWED")
    return Integrity(*values, stable_hash(("apex-path-integrity-v1", values)))
