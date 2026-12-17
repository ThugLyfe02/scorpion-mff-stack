"""Nanosecond normalized MBP-1 admission and fixed-horizon execution research.

No network or DBN decoder is used. The declared record ordinal is local to the
pinned normalized export, NOT a CME channel sequence or proof of completeness.
Vendor capture time plus an explicit lag scenario is not local broker receipt.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from itertools import product

from .apex_attestation import Claim, TrustKey, digest, verify
from .apex_frontier import ARMS, FrontierPolicy
from .apex_futures import ROOTS, TICK_CENTS, Contract, Plan, Signal, identifier, integer
from .provenance import stable_hash

NS = 1_000_000
MAX_NS = 4_102_444_800_000_000_000
TICK_NANO = 250_000_000
F_LAST = 128
# Publisher-specific semantics, bad book/clock and replay snapshots require
# separate admission; none is silently treated as ordinary market data.
BAD_FLAGS = 32 | 8 | 4 | 2


@dataclass(frozen=True, slots=True)
class Segment:
    identity: str
    symbol: str
    publisher_id: int
    instrument_id: int
    start_ns: int
    end_ns: int
    declared_records: int
    original_export_sha256: str
    normalized_records_sha256: str
    definition_sha256: str
    increment_nano: int = TICK_NANO

    def __post_init__(self) -> None:
        identifier(self.identity)
        identifier(self.symbol)
        integer(self.publisher_id, 1, 65535)
        integer(self.instrument_id, 1, 2**32-1)
        integer(self.start_ns, 1, MAX_NS-1)
        integer(self.end_ns, self.start_ns+1, MAX_NS)
        integer(self.declared_records, 1, 1_000_000)
        for value in (self.original_export_sha256, self.normalized_records_sha256,
                      self.definition_sha256):
            digest(value)
        if self.increment_nano != TICK_NANO:
            raise ValueError("unverified tick size")


@dataclass(frozen=True, slots=True)
class NativeRecord:
    segment: str
    ordinal: int
    publisher_id: int
    instrument_id: int
    venue_sequence: int
    event_ns: int
    recv_ns: int
    flags: int
    depth: int
    bid_nano: int
    ask_nano: int
    bid_size: int
    ask_size: int

    def __post_init__(self) -> None:
        identifier(self.segment)
        integer(self.ordinal, 1, 1_000_000)
        integer(self.publisher_id, 1, 65535)
        integer(self.instrument_id, 1, 2**32-1)
        integer(self.venue_sequence, 0, 2**32-1)
        integer(self.event_ns, 1, 2**64-1)
        integer(self.recv_ns, 1, 2**64-1)
        integer(self.flags, 0, 255)
        integer(self.depth, 0, 255)
        integer(self.bid_nano, -(2**63), 2**63-1)
        integer(self.ask_nano, -(2**63), 2**63-1)
        integer(self.bid_size, 0, 2**32-1)
        integer(self.ask_size, 0, 2**32-1)


@dataclass(frozen=True, slots=True)
class Snapshot:
    event_ns: int
    recv_ns: int
    bid: int
    ask: int
    bid_size: int
    ask_size: int

    def price(self, side: int, stress: int) -> int:
        return self.ask+stress if side == 1 else self.bid-stress


@dataclass(frozen=True, slots=True)
class SegmentAudit:
    segment: Segment
    blockers: tuple[str, ...]
    received_records: int
    terminal_snapshots: int
    snapshots: tuple[Snapshot, ...] | None


@dataclass(frozen=True, slots=True)
class NativeAdmission:
    contract_sha256: str
    records_sha256: str
    review_sha256: str
    audits: tuple[SegmentAudit, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    verifies_vendor_identity: bool = False
    verifies_market_data_completeness: bool = False
    authorizes_orders: bool = False


def admit_native(contracts: tuple[Contract, ...], segments: tuple[Segment, ...],
                 records: tuple[NativeRecord, ...], claim: Claim,
                 reviewer: TrustKey) -> NativeAdmission:
    if not 1 <= len(segments) <= 2000 or len(records) > 1_000_000:
        raise ValueError("native capture bound")
    registry = {c.symbol: c for c in contracts}
    if len(registry) != len(contracts):
        raise ValueError("duplicate contracts")
    by_segment = {s.identity: s for s in segments}
    if len(by_segment) != len(segments) or any(s.symbol not in registry for s in segments):
        raise ValueError("native segment registry")
    scope = stable_hash((contracts, segments, stable_hash(records)))
    verify(claim, reviewer, "apex-native-capture-review", "MARKET_DATA_REVIEWER", scope)
    groups: dict[str, list[NativeRecord]] = defaultdict(list)
    windows: dict[str, list[Segment]] = defaultdict(list)
    instrument_windows: dict[tuple[int, int], list[Segment]] = defaultdict(list)
    for s in segments:
        windows[s.symbol].append(s)
        instrument_windows[(s.publisher_id, s.instrument_id)].append(s)
        contract = registry[s.symbol]
        if (not contract.start_ms*NS <= s.start_ns < s.end_ns <= contract.end_ms*NS
                or s.end_ns > claim.signed_ms*NS):
            raise ValueError("segment outside dated contract or signed observation")
    for family in (*windows.values(), *instrument_windows.values()):
        ordered = sorted(family, key=lambda a: a.start_ns)
        if any(a.end_ns > b.start_ns for a, b in zip(ordered, ordered[1:], strict=False)):
            raise ValueError("ambiguous overlapping segment")
    for r in records:
        if r.segment not in by_segment:
            raise ValueError("unbound native record")
        groups[r.segment].append(r)
    audits: list[SegmentAudit] = []
    for s in segments:
        rows = groups[s.identity]
        issues: set[str] = set()
        if len(rows) != s.declared_records:
            issues.add("DECLARED_COUNT_MISMATCH")
        if stable_hash(tuple(rows)) != s.normalized_records_sha256:
            issues.add("NORMALIZED_EXPORT_DIGEST_MISMATCH")
        snapshots: list[Snapshot] = []
        pending: tuple[int, int] | None = None
        previous_recv = previous_event = 0
        terminal_events: set[tuple[int, int]] = set()
        for ordinal, r in enumerate(rows, 1):
            if r.ordinal != ordinal:
                issues.add("LOCAL_EXPORT_ORDINAL_GAP")
            if (r.publisher_id, r.instrument_id) != (s.publisher_id, s.instrument_id):
                issues.add("INSTRUMENT_IDENTITY_MISMATCH")
            if not s.start_ns <= r.event_ns <= r.recv_ns < s.end_ns:
                issues.add("CLOCK_OR_COVERAGE_INVALID")
            if r.recv_ns < previous_recv or r.event_ns < previous_event:
                issues.add("REORDERED_CLOCK")
            previous_recv, previous_event = r.recv_ns, r.event_ns
            if r.flags & BAD_FLAGS:
                issues.add("BAD_OR_UNREVIEWED_VENDOR_FLAGS")
            if r.depth != 0:
                issues.add("UNEXPECTED_BOOK_DEPTH")
            event = (r.event_ns, r.venue_sequence)
            if pending is not None and event != pending:
                issues.add("UNTERMINATED_VENDOR_EVENT")
            pending = event
            if not r.flags & F_LAST:
                continue
            pending = None
            if event in terminal_events:
                issues.add("DUPLICATE_TERMINAL_EVENT")
            terminal_events.add(event)
            # Only terminal event states are executable candidates. Intermediate
            # quotes remain in the bound record digest, never treated as BBO.
            if (r.bid_nano <= 0 or r.ask_nano <= r.bid_nano
                    or r.bid_nano % TICK_NANO or r.ask_nano % TICK_NANO
                    or r.ask_nano//TICK_NANO > 10_000_000
                    or not 0 < min(r.bid_size, r.ask_size) <= max(r.bid_size, r.ask_size)
                    <= 1_000_000):
                issues.add("INVALID_TERMINAL_BOOK")
                continue
            if snapshots and r.recv_ns <= snapshots[-1].recv_ns:
                issues.add("EXACT_RECEIPT_TIE")
            snapshots.append(Snapshot(r.event_ns, r.recv_ns, r.bid_nano//TICK_NANO,
                                      r.ask_nano//TICK_NANO, r.bid_size, r.ask_size))
        if pending is not None:
            issues.add("UNTERMINATED_VENDOR_EVENT")
        if not snapshots:
            issues.add("NO_TERMINAL_BOOKS")
        audits.append(SegmentAudit(s, tuple(sorted(issues)), len(rows), len(snapshots),
                                   None if issues else tuple(snapshots)))
    material = (stable_hash(contracts), stable_hash(records), stable_hash((scope, claim)),
                tuple(audits))
    return NativeAdmission(*material, stable_hash(("apex-native-admission-v1", material)))


@dataclass(frozen=True, slots=True)
class NativePolicy:
    modeled_capture_lag_ns: int
    max_quote_age_ns: int
    max_quote_gap_ns: int
    max_decision_wait_ns: int

    def __post_init__(self) -> None:
        integer(self.modeled_capture_lag_ns, 0, 60_000*NS)
        integer(self.max_quote_age_ns, 1, 60_000*NS)
        integer(self.max_quote_gap_ns, 1, 60_000*NS)
        integer(self.max_decision_wait_ns, 1, 60_000*NS)


@dataclass(frozen=True, slots=True)
class NativeRow:
    signal: str
    root: str
    arm: str
    delay_ms: int
    stress_ticks: int
    status: str
    segment: str | None = None
    decision_ns: int | None = None
    entry_ns: int | None = None
    exit_ns: int | None = None
    net2: int | None = None
    worst_mark2: int | None = None
    best_mark2: int | None = None


@dataclass(frozen=True, slots=True)
class NativeReplay:
    admission_sha256: str
    plan_sha256: str
    policy_sha256: str
    frontier_policy_sha256: str
    rows: tuple[NativeRow, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    verifies_actual_fills: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


@dataclass(frozen=True, slots=True)
class _Book:
    snapshots: tuple[Snapshot, ...]
    clocks: tuple[int, ...]


def _usable(q: Snapshot, now: int, p: NativePolicy, c: Contract, stress: int) -> bool:
    return (q.recv_ns+p.modeled_capture_lag_ns <= now
            and now-q.event_ns <= p.max_quote_age_ns
            and min(q.bid_size, q.ask_size) >= c.quantity and q.bid > stress)


def _before(book: _Book, when: int, p: NativePolicy, c: Contract, stress: int) -> Snapshot | None:
    i = bisect_left(book.clocks, when)-1
    if i < 0:
        return None
    q = book.snapshots[i]
    return q if _usable(q, when, p, c, stress) else None


def _forward(book: _Book, when: int, limit: int) -> int | None:
    # Delay and ties are explicitly modeled. The first subsequent received
    # event whose exchange timestamp is strictly after the decision is used.
    for i in range(bisect_right(book.clocks, when), len(book.clocks)):
        if book.clocks[i] > limit:
            return None
        if book.snapshots[i].event_ns > when:
            return i
    return None


def _run(s: Signal, c: Contract, segment: Segment, book: _Book, plan: Plan,
         fp: FrontierPolicy, p: NativePolicy, delay: int, stress: int, arm: str) -> NativeRow:
    start = s.received_ms*NS
    cutoff = start+delay*NS
    end = start+plan.horizon_ms*NS
    prefix = (s.identity, c.root, arm, delay, stress)
    if cutoff >= end:
        return NativeRow(*prefix, "WINDOW_EXPIRED", segment.identity)
    decision = cutoff
    if arm in ("DISPLACEMENT_GATE", "RETRACE"):
        anchor, obs = _before(book, start, p, c, stress), _before(book, cutoff, p, c, stress)
        if anchor is None or obs is None:
            return NativeRow(*prefix, "FEATURE_UNKNOWN", segment.identity)
        threshold = 2*fp.max_displacement_ticks
        anchor_mid2 = anchor.bid+anchor.ask

        def qualifies(q: Snapshot) -> bool:
            return (s.side*(q.bid+q.ask-anchor_mid2) <= threshold
                    and q.ask-q.bid <= fp.max_spread_ticks)

        if not qualifies(obs):
            if arm == "DISPLACEMENT_GATE":
                return NativeRow(*prefix, "ABSTAIN", segment.identity, cutoff, net2=0)
            last = obs.recv_ns+p.modeled_capture_lag_ns
            deadline = min(cutoff+fp.retrace_wait_ms*NS, end-1)
            decision = -1
            for retrace_index in range(bisect_left(book.clocks, cutoff), len(book.clocks)):
                q, now = book.snapshots[retrace_index], book.clocks[retrace_index]
                if now-last > p.max_quote_gap_ns or not _usable(q, now, p, c, stress):
                    break
                if now > deadline:
                    return NativeRow(*prefix, "ABSTAIN", segment.identity, deadline, net2=0)
                last = now
                if now > cutoff and q.event_ns > cutoff and qualifies(q):
                    decision = now
                    break
            if decision < 0:
                return NativeRow(*prefix, "WAIT_UNKNOWN", segment.identity)
    i = _forward(book, decision, min(end-1, decision+p.max_decision_wait_ns))
    j = _forward(book, end, end+p.max_decision_wait_ns)
    if i is None or j is None or i >= j:
        return NativeRow(*prefix, "ENDPOINT_UNKNOWN", segment.identity, decision)
    side = -s.side if arm == "REVERSE" else s.side
    entry, exit_quote = book.snapshots[i], book.snapshots[j]
    unit = TICK_CENTS[c.root]*c.quantity
    fees2 = 4*c.fee_cents*c.quantity
    entry_price = entry.price(side, stress)
    last = book.clocks[i]
    worst = best = 0
    for k in range(i, j+1):
        now, q = book.clocks[k], book.snapshots[k]
        if now-last > p.max_quote_gap_ns or not _usable(q, now, p, c, stress):
            return NativeRow(*prefix, "PATH_UNKNOWN", segment.identity, decision,
                             book.clocks[i], book.clocks[j])
        last = now
        mark = 2*side*(q.price(-side, stress)-entry_price)*unit-fees2
        worst, best = min(worst, mark), max(best, mark)
    net = 2*side*(exit_quote.price(-side, stress)-entry_price)*unit-fees2
    return NativeRow(*prefix, "MODELED", segment.identity, decision, book.clocks[i],
                     book.clocks[j], net, worst, best)


def replay_native(plan: Plan, admission: NativeAdmission, fp: FrontierPolicy,
                  policy: NativePolicy) -> NativeReplay:
    raw = (admission.contract_sha256, admission.records_sha256, admission.review_sha256,
           admission.audits)
    if (admission.contract_sha256 != stable_hash(plan.contracts)
            or admission.report_sha256 != stable_hash(("apex-native-admission-v1", raw))):
        raise ValueError("native admission binding")
    if len(plan.signals)*len(plan.delays_ms)*len(plan.stress_ticks)*len(ARMS)*2 > 100_000:
        raise ValueError("native replay cell bound")
    by_symbol: dict[str, list[tuple[Segment, _Book]]] = defaultdict(list)
    for a in admission.audits:
        if a.blockers or a.snapshots is None:
            continue
        clocks = tuple(q.recv_ns+policy.modeled_capture_lag_ns for q in a.snapshots)
        by_symbol[a.segment.symbol].append((a.segment, _Book(a.snapshots, clocks)))
    rows: list[NativeRow] = []
    work = 0
    for s in plan.signals:
        start = s.received_ms*NS
        end = start+plan.horizon_ms*NS+policy.max_decision_wait_ns+1
        pair = [c for root in ROOTS[s.underlying] for c in plan.contracts
                if c.root == root and c.start_ms*NS <= start and end < c.end_ms*NS]
        matched = (len(pair) == 2 and pair[0].symbol[len(pair[0].root):]
                   == pair[1].symbol[len(pair[1].root):])
        for root, delay, stress, arm in product(ROOTS[s.underlying], plan.delays_ms,
                                                plan.stress_ticks, ARMS):
            prefix = (s.identity, root, arm, delay, stress)
            c = next((c for c in pair if c.root == root), None)
            if s.kind != "DIRECTIONAL" or not matched or c is None:
                rows.append(NativeRow(*prefix, "NON_DIRECTIONAL" if s.kind != "DIRECTIONAL"
                                      else "ROLL_UNKNOWN"))
                continue
            entry = next(((seg, b) for seg, b in by_symbol[c.symbol]
                          if seg.start_ns+policy.modeled_capture_lag_ns
                          <= start-policy.max_quote_age_ns
                          and end <= seg.end_ns+policy.modeled_capture_lag_ns), None)
            if entry is None:
                rows.append(NativeRow(*prefix, "SEGMENT_UNKNOWN"))
                continue
            segment, book = entry
            lo = bisect_left(book.clocks, start-policy.max_quote_age_ns)
            hi = bisect_right(book.clocks, end)
            work += hi-lo
            if work > 8_000_000:
                raise ValueError("native replay work bound")
            bounded = _Book(book.snapshots[lo:hi], book.clocks[lo:hi])
            rows.append(_run(s, c, segment, bounded, plan, fp, policy, delay, stress, arm))
    material = (admission.report_sha256, stable_hash(plan), stable_hash(policy),
                stable_hash(fp), tuple(rows))
    return NativeReplay(*material, stable_hash(("apex-native-replay-v1", material)))
