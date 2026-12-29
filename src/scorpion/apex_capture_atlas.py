"""Signal-specific native capture coverage before any strategy comparison."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from .apex_futures import ROOTS, Plan, integer
from .apex_native import NS, NativeAdmission, NativePolicy, Snapshot
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Coverage:
    signal: str
    symbol: str | None
    delay_ms: int
    observed_quotes: int
    max_gap_ns: int | None
    max_spread_ticks: int | None
    min_two_sided_depth: int | None
    stale_quotes: int
    first_entry_wait_ns: int | None
    endpoint_wait_ns: int | None
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Atlas:
    plan_sha256: str
    capture_sha256: str
    policy_sha256: str
    size: str
    quantity: int
    cells: tuple[Coverage, ...]
    ready: int
    report_sha256: str
    authority: str = "CAPTURE_DIAGNOSTICS_ONLY"
    establishes_vendor_completeness: bool = False
    authorizes_orders: bool = False


def atlas(plan: Plan, admitted: NativeAdmission, policy: NativePolicy, size: str,
          quantity: int) -> Atlas:
    material = (admitted.contract_sha256, admitted.records_sha256, admitted.review_sha256,
                admitted.audits)
    if (admitted.report_sha256 != stable_hash(("apex-native-admission-v1", material))
            or admitted.contract_sha256 != stable_hash(plan.contracts)
            or size not in ("MINI", "MICRO")):
        raise ValueError("capture atlas binding")
    integer(quantity, 1, 10 if size == "MICRO" else 1)
    indexes = {a.segment.identity: tuple(q.recv_ns+policy.modeled_capture_lag_ns
                                        for q in a.snapshots)
               for a in admitted.audits if not a.blockers and a.snapshots}
    cells: list[Coverage] = []
    work = 0
    for s in plan.signals:
        root = ROOTS[s.underlying][int(size == "MICRO")]
        start = s.received_ms*NS
        horizon = start+plan.horizon_ms*NS
        end = horizon+policy.max_decision_wait_ns
        dated = [c for c in plan.contracts if c.root == root
                 and c.start_ms*NS <= start < end < c.end_ms*NS]
        symbol = dated[0].symbol if len(dated) == 1 else None
        candidates = [a for a in admitted.audits if a.segment.symbol == symbol
                      and a.segment.start_ns+policy.modeled_capture_lag_ns
                      <= start-policy.max_quote_age_ns
                      and end < a.segment.end_ns+policy.modeled_capture_lag_ns]
        for delay in plan.delays_ms:
            flags: set[str] = set()
            quotes: tuple[Snapshot, ...] = ()
            clocks: tuple[int, ...] = ()
            entry_wait = endpoint_wait = None
            gap = spread = depth = None
            stale = 0
            decision = start+delay*NS
            if s.kind != "DIRECTIONAL":
                flags.add("NON_DIRECTIONAL")
            if symbol is None:
                flags.add("DATED_CONTRACT_UNKNOWN")
            if decision >= horizon:
                flags.add("ENTRY_WINDOW_EXPIRED")
            if len(candidates) != 1:
                flags.add("SEGMENT_COVERAGE_UNKNOWN")
            elif candidates[0].blockers or candidates[0].snapshots is None:
                flags.add("SEGMENT_NOT_ADMITTED")
            else:
                a = candidates[0]
                full = indexes[a.segment.identity]
                lo, hi = bisect_left(full, start), bisect_right(full, end)
                clocks = full[lo:hi]
                quotes = (a.snapshots or ())[lo:hi]
                work += len(quotes)
                if work > 4_000_000:
                    raise ValueError("coverage work bound")
                if not quotes:
                    flags.add("NO_QUOTES")
                else:
                    points = (start, *clocks, end)
                    gap = max(b-a for a, b in zip(points, points[1:], strict=False))
                    spread = max(q.ask-q.bid for q in quotes)
                    depth = min(min(q.ask_size, q.bid_size) for q in quotes)
                    stale = sum(t-q.event_ns > policy.max_quote_age_ns
                                for t, q in zip(clocks, quotes, strict=True))
                    if gap > policy.max_quote_gap_ns:
                        flags.add("WINDOW_GAP")
                    if stale:
                        flags.add("WINDOW_STALE_QUOTES")
                    if depth < quantity:
                        flags.add("WINDOW_DEPTH_SHORTFALL")
                    for when, limit, label in (
                        (decision, min(horizon-1, decision+policy.max_decision_wait_ns), "ENTRY"),
                        (horizon, end, "ENDPOINT"),
                    ):
                        first = next((t for t, q in zip(clocks, quotes, strict=True)
                                      if when < t <= limit and q.event_ns > when), None)
                        if first is None:
                            flags.add(label+"_UNKNOWN")
                        elif label == "ENTRY":
                            entry_wait = first-when
                        else:
                            endpoint_wait = first-when
            cells.append(Coverage(s.identity, symbol, delay, len(quotes), gap, spread, depth, stale,
                                  entry_wait, endpoint_wait, tuple(sorted(flags))))
    values = (stable_hash(plan), admitted.report_sha256, stable_hash(policy), size, quantity,
              tuple(cells), sum(not c.blockers for c in cells))
    return Atlas(*values, stable_hash(("apex-capture-atlas-v1", values)))
