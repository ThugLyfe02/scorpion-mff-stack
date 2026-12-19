"""Replay overlapping modeled exposure paths without cross-signal netting.

Computes sampled gross concurrent exposure, not guaranteed continuous risk.
Unknown paths prevent full-roster conclusions. No allocation or routing.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_futures import Plan, identifier, integer
from .apex_path_integrity import Integrity
from .apex_runner_native import PathMark, RunnerReport
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class OverlapPolicy:
    arm: str
    delay_ms: int
    stress_ticks: int
    gross_cap_micro: int
    index_cap_micro: int
    max_mark_age_ns: int

    def __post_init__(self) -> None:
        identifier(self.arm)
        integer(self.delay_ms, 0, 120000)
        integer(self.stress_ticks, 0, 100)
        integer(self.gross_cap_micro, 1, 100000)
        integer(self.index_cap_micro, 1, 100000)
        integer(self.max_mark_age_ns, 1, 60_000_000_000)


@dataclass(frozen=True, slots=True)
class Collision:
    ns: int
    gross_micro: int
    nq_micro: int
    es_micro: int
    active_signals: int
    marked_equity_cents: int | None
    observed_drawdown_cents: int | None
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Overlap:
    evidence_sha256: str
    samples: tuple[Collision, ...]
    unknown_signals: tuple[str, ...]
    peak_observed_micro: int
    peak_observed_index_micro: int
    maximum_marked_drawdown_cents: int | None
    simultaneous_index_samples: int
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "MODELED_CONCURRENT_EXPOSURE_ONLY"
    establishes_continuous_drawdown: bool = False
    establishes_margin_requirements: bool = False
    authorizes_orders: bool = False


def analyze(plan: Plan, report: RunnerReport, checked: Integrity, policy: OverlapPolicy,
            seal: Claim, custodian: TrustKey, review: Claim, researcher: TrustKey) -> Overlap:
    distinct_keys(custodian, researcher)
    pin = stable_hash((stable_hash(plan), report.policy_sha256, policy))
    verify(seal, custodian, "apex-overlap-seal", "CUSTODIAN", pin)
    verify(review, researcher, "apex-overlap-review", "RESEARCHER",
           stable_hash((pin, report.report_sha256, checked.report_sha256)))
    raw = (report.plan_sha256, report.admission_sha256, report.policy_sha256, report.paths)
    audit = (checked.runner_sha256, checked.capture_sha256, checked.cells, checked.verified,
             checked.unknown, checked.invalid, checked.status)
    if (seal.signed_ms >= review.signed_ms or report.plan_sha256 != stable_hash(plan)
            or report.report_sha256 != stable_hash(("apex-native-runners-v1", raw))
            or checked.report_sha256 != stable_hash(("apex-path-integrity-v1", audit))
            or checked.runner_sha256 != report.report_sha256 or checked.invalid):
        raise ValueError("overlap evidence binding")
    paths = [r for r in report.paths if (r.policy, r.delay_ms, r.stress_ticks)
             == (policy.arm, policy.delay_ms, policy.stress_ticks)]
    checks = [c for c in checked.cells if (c.arm, c.delay_ms, c.stress_ticks)
              == (policy.arm, policy.delay_ms, policy.stress_ticks)]
    by_signal = {c.signal: c for c in checks}
    signals = {s.identity: s for s in plan.signals}
    if (len(paths) != len(signals) or {r.signal for r in paths} != set(signals)
            or len(checks) != len(signals) or set(by_signal) != set(signals)):
        raise ValueError("complete overlap roster")
    events: dict[int, list[tuple[str, PathMark]]] = defaultdict(list)
    roots = {c.symbol: c.root for c in plan.contracts}
    factors: dict[str, int] = {}
    indexes: dict[str, str] = {}
    unknown: list[str] = []
    total = 0
    for r in paths:
        if by_signal[r.signal].status != "VERIFIED":
            unknown.append(r.signal)
            continue
        if r.net_cents is None or r.symbol not in roots or not r.marks:
            raise ValueError("verified path has no economics")
        root = roots[r.symbol]
        factors[r.signal] = 1 if root.startswith("M") else 10
        indexes[r.signal] = "NQ" if root in ("NQ", "MNQ") else "ES"
        total += len(r.marks)
        if total > 200_000:
            raise ValueError("overlap event work bound")
        for m in r.marks:
            events[m.ns].append((r.signal, m))
    states: dict[str, PathMark] = {}
    closed_cash = 0
    gross_peak = index_peak = simultaneous = peak_equity = worst_dd = 0
    complete = not unknown
    blockers: set[str] = {"UNKNOWN_SIGNAL_PATHS"} if unknown else set()
    samples: list[Collision] = []
    # Equal clocks are processed as one batch; no invented intra-clock order.
    work = 0
    for now, updates in sorted(events.items()):
        for signal, mark in updates:
            if mark.remaining:
                states[signal] = mark
            else:
                states.pop(signal, None)
                closed_cash += mark.realized_cents
        work += len(states)
        if work > 4_000_000:
            raise ValueError("overlap active state work bound")
        nq = sum(m.remaining*factors[s] for s, m in states.items() if indexes[s] == "NQ")
        es = sum(m.remaining*factors[s] for s, m in states.items() if indexes[s] == "ES")
        gross = nq+es
        gross_peak = max(gross_peak, gross)
        index_peak = max(index_peak, nq, es)
        simultaneous += bool(nq and es)
        local: set[str] = set()
        if gross > policy.gross_cap_micro:
            local.add("GROSS_CAP_OBSERVED")
        if max(nq, es) > policy.index_cap_micro:
            local.add("INDEX_CAP_OBSERVED")
        fresh = all(now-m.ns <= policy.max_mark_age_ns for m in states.values())
        equity = dd = None
        if not fresh:
            local.add("STALE_CROSS_SIGNAL_MARK")
            complete = False
        if fresh and not unknown:
            equity = closed_cash+sum(m.liquidation_cents for m in states.values())
            peak_equity = max(peak_equity, equity)
            dd = peak_equity-equity
            worst_dd = max(worst_dd, dd)
        blockers.update(local)
        samples.append(Collision(now, gross, nq, es, len(states), equity, dd, tuple(sorted(local))))
    if states:
        raise ValueError("verified terminal closure required")
    values = (stable_hash((pin, seal, review)), tuple(samples), tuple(sorted(unknown)),
              gross_peak, index_peak, worst_dd if complete and samples else None,
              simultaneous, tuple(sorted(blockers)))
    return Overlap(*values, stable_hash(("apex-overlap-v1", values)))
