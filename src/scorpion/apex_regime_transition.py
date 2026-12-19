"""Receipt-causal regime features and finite-roster transition diagnostics.

Classifies the book BEFORE signal receipt using fixed dated futures, not a
continuous chart, and compares matched modeled exits after independently
audited replay. No forecast, inferred causal edge, or order authority.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_futures import ROOTS, Plan, Signal, identifier, integer
from .apex_native import MAX_NS, NS, NativeAdmission, NativePolicy
from .apex_path_integrity import Integrity
from .apex_runner_native import RunnerReport, Session
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    sessions: tuple[Session, ...]
    baseline: str
    candidates: tuple[str, ...]
    lookback_ns: int
    grid_steps: int
    direction_ppm: int
    range_ppm: int
    max_transition_gap_ns: int
    clip_cents: int
    minimum_group: int

    def __post_init__(self) -> None:
        identifier(self.baseline)
        if (not 2 <= len(self.sessions) <= 128 or not 1 <= len(self.candidates) <= 16
                or self.baseline in self.candidates
                or self.candidates != tuple(sorted(set(self.candidates)))
                or len({s.identity for s in self.sessions}) != len(self.sessions)
                or any(not s.signals for s in self.sessions)
                or any(a.end_ns > b.start_ns for a, b in zip(self.sessions, self.sessions[1:],
                                                            strict=False))):
            raise ValueError("transition family")
        for arm in self.candidates:
            identifier(arm)
        integer(self.lookback_ns, 2, 3_600_000*NS)
        integer(self.grid_steps, 2, 64)
        if self.lookback_ns % self.grid_steps:
            raise ValueError("exact evenly spaced grid")
        integer(self.direction_ppm, 1, 1_000_000)
        integer(self.range_ppm, 1, 1_000_000)
        integer(self.max_transition_gap_ns, 1, 7*24*3_600_000*NS)
        integer(self.clip_cents, 1, 100_000_000)
        integer(self.minimum_group, 1, 2000)


@dataclass(frozen=True, slots=True)
class Feature:
    signal: str
    underlying: str
    receipt_ns: int
    symbol: str | None
    regime: str
    direction_ppm: Rational | None
    range_ppm: Rational | None
    sampled: int
    blocker: str | None


@dataclass(frozen=True, slots=True)
class Transition:
    signal: str
    previous_signal: str | None
    state: str


@dataclass(frozen=True, slots=True)
class Cell:
    arm: str
    delay_ms: int
    stress_ticks: int
    underlying: str
    transition: str
    count: int
    matched: int
    lower_cents: Rational
    upper_cents: Rational
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Report:
    family_sha256: str
    capture_sha256: str
    runner_sha256: str
    integrity_sha256: str
    features: tuple[Feature, ...]
    transitions: tuple[Transition, ...]
    cells: tuple[Cell, ...]
    report_sha256: str
    establishes_live_regime_prediction: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False
    authority: str = "RECEIPT_CAUSAL_RESEARCH_ONLY"


def feature(plan: Plan, capture: NativeAdmission, native: NativePolicy,
            policy: Policy, signal: Signal,
            index: dict[str, tuple[int, ...]] | None = None) -> Feature:
    cutoff = signal.received_ms*NS
    start = cutoff-policy.lookback_ns
    root = ROOTS[signal.underlying][0]
    candidates = [c for c in plan.contracts if c.root == root and
                  c.start_ms*NS <= start < cutoff < c.end_ms*NS]

    def unknown(reason: str, symbol: str | None = None, sampled: int = 0) -> Feature:
        return Feature(signal.identity, signal.underlying, cutoff, symbol, "UNKNOWN",
                       None, None, sampled, reason)

    if len(candidates) != 1 or not 1 <= start < cutoff <= MAX_NS:
        return unknown("DATED_WINDOW_UNAVAILABLE")
    symbol = candidates[0].symbol
    matching = [a for a in capture.audits if a.segment.symbol == symbol and not a.blockers
                and a.snapshots
                and a.segment.start_ns+native.modeled_capture_lag_ns <=
                start-native.max_quote_age_ns
                and cutoff < a.segment.end_ns+native.modeled_capture_lag_ns]
    if len(matching) != 1:
        return unknown("CONTINUOUS_ADMITTED_WINDOW_UNAVAILABLE", symbol)
    books = matching[0].snapshots
    if books is None:
        raise AssertionError("admitted snapshots")
    clocks = (index[matching[0].segment.identity] if index is not None else
              tuple(q.recv_ns+native.modeled_capture_lag_ns for q in books))
    interval = policy.lookback_ns//policy.grid_steps
    # Every grid sample uses strictly earlier modeled receipt, never equal-time.
    mids: list[int] = []
    for instant in range(start, cutoff+1, interval):
        i = bisect_left(clocks, instant)-1
        if i < 0 or instant-books[i].event_ns > native.max_quote_age_ns:
            return unknown("GRID_QUOTE_MISSING_OR_STALE", symbol, len(mids))
        mids.append(books[i].bid+books[i].ask)
    first = bisect_left(clocks, start)-1
    last = bisect_left(clocks, cutoff)-1
    if last-first > 100_000 or any(clocks[j+1]-clocks[j] > native.max_quote_gap_ns
                                   for j in range(first, last)):
        return unknown("PRE_RECEIPT_GAP", symbol, len(mids))
    direction = Fraction((mids[-1]-mids[0])*1_000_000, mids[0])
    width = Fraction((max(mids)-min(mids))*1_000_000, mids[0])
    motion = ("UP" if direction >= policy.direction_ppm else
              "DOWN" if direction <= -policy.direction_ppm else "FLAT")
    band = "WIDE" if width >= policy.range_ppm else "NARROW"
    return Feature(signal.identity, signal.underlying, cutoff, symbol, motion+"_"+band,
                   Rational.of(direction), Rational.of(width), len(mids), None)


def transitions(features: tuple[Feature, ...], max_gap: int) -> tuple[Transition, ...]:
    previous: dict[str, Feature] = {}
    ties: dict[tuple[str, int], int] = {}
    for f in features:
        key = (f.underlying, f.receipt_ns)
        ties[key] = ties.get(key, 0)+1
    result = []
    for f in sorted(features, key=lambda x: (x.receipt_ns, x.underlying, x.signal)):
        p = previous.get(f.underlying)
        if ties[(f.underlying, f.receipt_ns)] != 1:
            state = "AMBIGUOUS_RECEIPT_TIE"
        elif p is None:
            state = "FIRST_OBSERVATION"
        elif ties[(p.underlying, p.receipt_ns)] != 1:
            state = "PRIOR_RECEIPT_TIE"
        elif f.receipt_ns-p.receipt_ns > max_gap:
            state = "OBSERVATION_GAP"
        elif f.regime == "UNKNOWN" or p.regime == "UNKNOWN":
            state = "UNKNOWN_REGIME"
        elif p.symbol != f.symbol:
            state = "CONTRACT_ROLL"
        else:
            state = p.regime+"->"+f.regime
        # Do not attribute a predecessor within the same receipt-time tie.
        result.append(Transition(f.signal, p.signal if p and p.receipt_ns < f.receipt_ns
                                 and state not in ("AMBIGUOUS_RECEIPT_TIE", "PRIOR_RECEIPT_TIE")
                                 else None, state))
        previous[f.underlying] = f
    return tuple(result)


def evaluate(plan: Plan, capture: NativeAdmission, native: NativePolicy, runner: RunnerReport,
             audit: Integrity, policy: Policy, seal: Claim, custodian: TrustKey,
             proof: Claim, researcher: TrustKey) -> Report:
    distinct_keys(custodian, researcher)
    family = stable_hash((stable_hash(plan), runner.policy_sha256, native, policy))
    verify(seal, custodian, "apex-transition-seal", "CUSTODIAN", family)
    verify(proof, researcher, "apex-transition-review", "RESEARCHER",
           stable_hash((family, capture.report_sha256, runner.report_sha256, audit.report_sha256)))
    raw = (runner.plan_sha256, runner.admission_sha256, runner.policy_sha256, runner.paths)
    checked = (audit.runner_sha256, audit.capture_sha256, audit.cells, audit.verified,
               audit.unknown, audit.invalid, audit.status)
    material = (capture.contract_sha256, capture.records_sha256, capture.review_sha256,
                capture.audits)
    if (capture.contract_sha256 != stable_hash(plan.contracts)
            or capture.report_sha256 != stable_hash(("apex-native-admission-v1", material))
            or runner.plan_sha256 != stable_hash(plan)
            or runner.admission_sha256 != capture.report_sha256
            or runner.report_sha256 != stable_hash(("apex-native-runners-v1", raw))
            or audit.report_sha256 != stable_hash(("apex-path-integrity-v1", checked))
            or audit.runner_sha256 != runner.report_sha256
            or audit.capture_sha256 != capture.report_sha256 or audit.invalid
            or seal.signed_ms*NS >= min(s.received_ms*NS-policy.lookback_ns for s in plan.signals)
            or proof.signed_ms*NS < policy.sessions[-1].end_ns):
        raise ValueError("sealed transition evidence binding")
    signals = {s.identity: s for s in plan.signals}
    sessions = {i: s for s in policy.sessions for i in s.signals}
    if (set(sessions) != set(signals) or len(sessions) != sum(len(s.signals)
                                                            for s in policy.sessions)
            or any(s.kind != "DIRECTIONAL"
                   or not sessions[i].start_ns <= s.received_ms*NS < sessions[i].end_ns
                   for i, s in signals.items())):
        raise ValueError("complete directional roster")
    paths = {(p.signal, p.policy, p.delay_ms, p.stress_ticks): p for p in runner.paths}
    checks = {(c.signal, c.arm, c.delay_ms, c.stress_ticks): c for c in audit.cells}
    expected = {(i, a, d, t) for i in signals for a in (*policy.candidates, policy.baseline)
                for d in plan.delays_ms for t in plan.stress_ticks}
    if (set(paths) != expected or set(checks) != expected or len(paths) != len(runner.paths)
            or len(checks) != len(audit.cells) or len(expected) > 200_000):
        raise ValueError("transition analysis work bound")
    index = {a.segment.identity: tuple(q.recv_ns+native.modeled_capture_lag_ns
                                      for q in a.snapshots)
             for a in capture.audits if a.snapshots is not None}
    features = tuple(feature(plan, capture, native, policy, s, index) for s in plan.signals)
    changes = transitions(features, policy.max_transition_gap_ns)
    group: dict[tuple[str, str], list[str]] = {}
    for change in changes:
        group.setdefault((signals[change.signal].underlying, change.state), []).append(change.signal)
    cells = []
    cap = policy.clip_cents
    for arm in policy.candidates:
        for delay in plan.delays_ms:
            for stress in plan.stress_ticks:
                for (underlying, state), ids in sorted(group.items()):
                    known = []
                    for i in ids:
                        ka, kb = (i, arm, delay, stress), (i, policy.baseline, delay, stress)
                        a, b = paths[ka], paths[kb]
                        if (checks[ka].status != "VERIFIED" or checks[kb].status != "VERIFIED"
                                or a.net_cents is None or b.net_cents is None
                                or not a.marks or not b.marks or a.symbol != b.symbol
                                or a.marks[0].executed_quantity != b.marks[0].executed_quantity
                                or any(not sessions[i].start_ns <= m.ns < sessions[i].end_ns
                                       for p in (a, b) for m in p.marks)):
                            continue
                        known.append(max(-cap, min(cap, a.net_cents-b.net_cents)))
                    missing = len(ids)-len(known)
                    blockers = []
                    if "->" not in state:
                        blockers.append("TRANSITION_UNAVAILABLE")
                    if missing:
                        blockers.append("MISSING_MATCHED_PATHS")
                    if len(known) < policy.minimum_group:
                        blockers.append("INSUFFICIENT_GROUP")
                    cells.append(Cell(arm, delay, stress, underlying, state, len(ids), len(known),
                                      Rational.of(Fraction(sum(known)-missing*cap, len(ids))),
                                      Rational.of(Fraction(sum(known)+missing*cap, len(ids))),
                                      tuple(blockers)))
    values = (family, capture.report_sha256, runner.report_sha256, audit.report_sha256,
              features, changes, tuple(cells))
    return Report(*values, stable_hash(("apex-regime-transition-v1", values)))
