"""Deduplicated, bounded capture repair proposals, never purchases or retry authority."""
from __future__ import annotations

from dataclasses import dataclass

from .apex_capture_atlas import Atlas
from .apex_futures import Plan, integer
from .apex_native import NS, NativePolicy
from .provenance import stable_hash

_REPAIR = {"SEGMENT_COVERAGE_UNKNOWN", "SEGMENT_NOT_ADMITTED", "NO_QUOTES"}


@dataclass(frozen=True, slots=True)
class RepairPolicy:
    max_window_ns: int
    max_requests: int

    def __post_init__(self) -> None:
        integer(self.max_window_ns, 1, 86_400*1_000_000_000)
        integer(self.max_requests, 1, 2000)


@dataclass(frozen=True, slots=True)
class Window:
    symbol: str
    start_ns: int
    end_ns: int
    signals: tuple[str, ...]
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Deferred:
    signal: str
    reason: str


@dataclass(frozen=True, slots=True)
class Repair:
    atlas_sha256: str
    policy_sha256: str
    windows: tuple[Window, ...]
    deferred: tuple[Deferred, ...]
    unmerged_symbol_ns: int
    proposed_symbol_ns: int
    distinct_signals: int
    report_sha256: str
    authority: str = "REPAIR_REVIEW_ONLY"
    establishes_cost_savings: bool = False
    authorizes_download: bool = False
    authorizes_orders: bool = False


def propose(plan: Plan, native: NativePolicy, coverage: Atlas, policy: RepairPolicy) -> Repair:
    material = (coverage.plan_sha256, coverage.capture_sha256, coverage.policy_sha256,
                coverage.size, coverage.quantity, coverage.cells, coverage.ready)
    if (coverage.report_sha256 != stable_hash(("apex-capture-atlas-v1", material))
            or coverage.plan_sha256 != stable_hash(plan)
            or coverage.policy_sha256 != stable_hash(native)):
        raise ValueError("repair atlas binding")
    signals = {s.identity: s for s in plan.signals}
    contracts = {c.symbol: c for c in plan.contracts}
    expected = {(s.identity, d) for s in plan.signals for d in plan.delays_ms}
    if ({(r.signal, r.delay_ms) for r in coverage.cells} != expected
            or len(coverage.cells) != len(expected)):
        raise ValueError("repair coverage roster")
    needs: dict[str, tuple[str, set[str]]] = {}
    deferred: set[tuple[str, str]] = set()
    for row in coverage.cells:
        if not row.blockers:
            continue
        flags = set(row.blockers)
        if signals[row.signal].kind != "DIRECTIONAL":
            deferred.add((row.signal, "NON_DIRECTIONAL"))
        elif row.symbol is None or row.symbol not in contracts:
            deferred.add((row.signal, "UNRESOLVED_DATED_CONTRACT"))
        elif flags & _REPAIR:
            old = needs.setdefault(row.signal, (row.symbol, set()))
            if old[0] != row.symbol:
                raise ValueError("conflicting repair symbol")
            old[1].update(flags & _REPAIR)
        else:
            # Thin/stale market conditions or a delay conflict do not imply a
            # second paid export would improve the observed data.
            deferred.add((row.signal, "MARKET_OR_POLICY_REVIEW_NOT_AUTOMATIC_REDOWNLOAD"))
    pending: list[Window] = []
    for signal, (symbol, reasons) in needs.items():
        s, c = signals[signal], contracts[symbol]
        start = s.received_ms*NS-native.max_quote_age_ns-native.modeled_capture_lag_ns
        end = ((s.received_ms+plan.horizon_ms)*NS+native.max_decision_wait_ns
               -native.modeled_capture_lag_ns+1)
        if not c.start_ms*NS <= start < end <= c.end_ms*NS:
            deferred.add((signal, "REPAIR_CROSSES_CONTRACT_WINDOW"))
        elif end-start > policy.max_window_ns:
            deferred.add((signal, "SINGLE_WINDOW_EXCEEDS_LIMIT"))
        else:
            pending.append(Window(symbol, start, end, (signal,), tuple(sorted(reasons))))
    initial = sum(w.end_ns-w.start_ns for w in pending)
    merged: list[Window] = []
    for window in sorted(pending, key=lambda w: (w.symbol, w.start_ns, w.end_ns)):
        if merged:
            previous = merged[-1]
            end = max(previous.end_ns, window.end_ns)
            if (previous.symbol == window.symbol and window.start_ns <= previous.end_ns
                    and end-previous.start_ns <= policy.max_window_ns):
                merged[-1] = Window(window.symbol, previous.start_ns, end,
                                    tuple(sorted(set(previous.signals+window.signals))),
                                    tuple(sorted(set(previous.reasons+window.reasons))))
                continue
        merged.append(window)
    chosen = merged[:policy.max_requests]
    for window in merged[policy.max_requests:]:
        deferred.update((s, "REQUEST_COUNT_CAP") for s in window.signals)
    values = (coverage.report_sha256, stable_hash(policy), tuple(chosen),
              tuple(Deferred(s, why) for s, why in sorted(deferred)), initial,
              sum(w.end_ns-w.start_ns for w in chosen), len({s for w in chosen for s in w.signals}))
    return Repair(*values, stable_hash(("apex-repair-frontier-v1", values)))
