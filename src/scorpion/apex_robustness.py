"""Pre-registered finite-roster strategy fragility and incremental-cost frontier.

All reported limits are for a clipped historical contrast, NOT a forecast,
confidence interval, actual trading cost or instruction to trade.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_futures import Plan, identifier, integer
from .apex_native import NS
from .apex_path_integrity import Integrity
from .apex_runner_native import RunnerReport, Session
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Stratum:
    session: str
    label: str

    def __post_init__(self) -> None:
        identifier(self.session)
        identifier(self.label)


@dataclass(frozen=True, slots=True)
class FragilityPolicy:
    sessions: tuple[Session, ...]
    strata: tuple[Stratum, ...]
    baseline: str
    candidates: tuple[str, ...]
    clip_cents: int
    incremental_cost_ceiling_cents: int
    minimum_coverage_bps: int

    def __post_init__(self) -> None:
        identifier(self.baseline)
        if (not 2 <= len(self.sessions) <= 128
                or not 1 <= len(self.candidates) <= 16
                or self.candidates != tuple(sorted(set(self.candidates)))
                or self.baseline in self.candidates
                or len({s.identity for s in self.sessions}) != len(self.sessions)
                or len(self.strata) != len(self.sessions)
                or {s.session for s in self.strata} != {s.identity for s in self.sessions}
                or any(a.end_ns > b.start_ns for a, b in zip(self.sessions, self.sessions[1:],
                                                            strict=False))):
            raise ValueError("fragility family roster")
        for c in self.candidates:
            identifier(c)
        integer(self.clip_cents, 1, 100_000_000)
        integer(self.incremental_cost_ceiling_cents, 0, 100_000)
        integer(self.minimum_coverage_bps, 1, 10_000)


@dataclass(frozen=True, slots=True)
class Group:
    label: str
    eligible: int
    matched: int
    lower_cents: Rational
    upper_cents: Rational
    coverage_ok: bool


@dataclass(frozen=True, slots=True)
class FragilityCell:
    arm: str
    delay_ms: int
    stress_ticks: int
    eligible: int
    matched: int
    lower_cents: Rational
    upper_cents: Rational
    missing_average_needed_cents: Rational | None
    worst_leave_session_lower_cents: Rational | None
    worst_leave_stratum_lower_cents: Rational | None
    extra_cost_tolerance_cents_per_contract: int | None
    tolerance_ceiling_reached: bool
    groups: tuple[Group, ...]
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Fragility:
    family_sha256: str
    runner_sha256: str
    integrity_sha256: str
    cells: tuple[FragilityCell, ...]
    report_sha256: str
    authority: str = "CLIPPED_HISTORICAL_SENSITIVITY_ONLY"
    establishes_out_of_sample_alpha: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


@dataclass(frozen=True, slots=True)
class Pair:
    session: str
    stratum: str
    delta_cents: int | None
    quantity: int


def _clip(x: int, cap: int) -> int:
    return max(-cap, min(cap, x))


def _bounds(pairs: list[Pair], cap: int, cost: int = 0) -> tuple[int, int, int]:
    known = sum(_clip(p.delta_cents-cost*p.quantity, cap)
                for p in pairs if p.delta_cents is not None)
    matched = sum(p.delta_cents is not None for p in pairs)
    missing = len(pairs)-matched
    return known-missing*cap, known+missing*cap, matched


def _deletion(pairs: list[Pair], cap: int, attribute: str) -> Rational | None:
    values = []
    labels = {p.session if attribute == "session" else p.stratum for p in pairs}
    for label in labels:
        rest = [p for p in pairs if (p.session if attribute == "session" else p.stratum) != label]
        if rest:
            values.append(Fraction(_bounds(rest, cap)[0], len(rest)))
    return Rational.of(min(values)) if values else None


def _cell(arm: str, delay: int, stress: int, pairs: list[Pair],
          policy: FragilityPolicy) -> FragilityCell:
    n, cap = len(pairs), policy.clip_cents
    lower, upper, matched = _bounds(pairs, cap)
    missing = n-matched
    known = lower+missing*cap
    groups: list[Group] = []
    blockers: set[str] = set()
    for label in sorted({p.stratum for p in pairs}):
        group = [p for p in pairs if p.stratum == label]
        lo, hi, count = _bounds(group, cap)
        sufficient = count*10000 >= len(group)*policy.minimum_coverage_bps
        if not sufficient:
            blockers.add("STRATUM_COVERAGE_SHORTFALL")
        if lo <= 0:
            blockers.add("STRATUM_NONPOSITIVE_LOWER")
        groups.append(Group(label, len(group), count, Rational.of(Fraction(lo, len(group))),
                            Rational.of(Fraction(hi, len(group))), sufficient))
    worst_session = _deletion(pairs, cap, "session")
    worst_stratum = _deletion(pairs, cap, "stratum")
    if lower <= 0:
        blockers.add("NONPOSITIVE_FULL_ROSTER_LOWER")
    if worst_session is None or worst_session.numerator <= 0:
        blockers.add("SESSION_CONCENTRATION")
    if worst_stratum is None or worst_stratum.numerator <= 0:
        blockers.add("STRATUM_CONCENTRATION")
    tolerance = None
    if lower > 0:
        # Clipping is applied after additional candidate-only cost. This
        # predicate is monotone; integer binary search gives exact tolerance.
        lo, hi = 0, policy.incremental_cost_ceiling_cents
        while lo < hi:
            trial = (lo+hi+1)//2
            if _bounds(pairs, cap, trial)[0] > 0:
                lo = trial
            else:
                hi = trial-1
        tolerance = lo
    return FragilityCell(arm, delay, stress, n, matched, Rational.of(Fraction(lower, n)),
                         Rational.of(Fraction(upper, n)),
                         Rational.of(Fraction(-known, missing)) if missing else None,
                         worst_session, worst_stratum, tolerance,
                         tolerance is not None and tolerance == policy.incremental_cost_ceiling_cents,
                         tuple(groups), tuple(sorted(blockers)))


def evaluate(plan: Plan, report: RunnerReport, audited: Integrity, policy: FragilityPolicy,
             seal: Claim, custodian: TrustKey, evidence: Claim,
             researcher: TrustKey) -> Fragility:
    distinct_keys(custodian, researcher)
    family = stable_hash((stable_hash(plan), report.policy_sha256, policy))
    verify(seal, custodian, "apex-fragility-seal", "CUSTODIAN", family)
    verify(evidence, researcher, "apex-fragility-review", "RESEARCHER",
           stable_hash((family, report.report_sha256, audited.report_sha256)))
    raw = (report.plan_sha256, report.admission_sha256, report.policy_sha256, report.paths)
    audit_raw = (audited.runner_sha256, audited.capture_sha256, audited.cells, audited.verified,
                 audited.unknown, audited.invalid, audited.status)
    if (seal.signed_ms >= evidence.signed_ms
            or evidence.signed_ms*NS < policy.sessions[-1].end_ns
            or report.plan_sha256 != stable_hash(plan)
            or report.report_sha256 != stable_hash(("apex-native-runners-v1", raw))
            or audited.report_sha256 != stable_hash(("apex-path-integrity-v1", audit_raw))
            or audited.runner_sha256 != report.report_sha256
            or audited.capture_sha256 != report.admission_sha256 or audited.invalid):
        raise ValueError("fragility evidence binding or invalid path")
    signal_session = {i: s for s in policy.sessions for i in s.signals}
    if (len(signal_session) != sum(len(s.signals) for s in policy.sessions)
            or set(signal_session) != {s.identity for s in plan.signals}
            or any(s.kind != "DIRECTIONAL" or not signal_session[s.identity].start_ns
                   <= s.received_ms*NS < signal_session[s.identity].end_ns for s in plan.signals)):
        raise ValueError("full directional session roster")
    lookup = {(r.signal, r.policy, r.delay_ms, r.stress_ticks): r for r in report.paths}
    checks = {(c.signal, c.arm, c.delay_ms, c.stress_ticks): c for c in audited.cells}
    roster = {(s.identity, a, d, t) for s in plan.signals
              for a in (policy.baseline, *policy.candidates)
              for d in plan.delays_ms for t in plan.stress_ticks}
    if (len(roster) > 50000 or set(lookup) != roster or len(lookup) != len(report.paths)
            or set(checks) != roster or len(checks) != len(audited.cells)):
        raise ValueError("complete matched family roster")
    labels = {s.session: s.label for s in policy.strata}
    cells: list[FragilityCell] = []
    for arm in policy.candidates:
        for delay in plan.delays_ms:
            for stress in plan.stress_ticks:
                pairs: list[Pair] = []
                for s in plan.signals:
                    session = signal_session[s.identity]
                    ka = (s.identity, arm, delay, stress)
                    kb = (s.identity, policy.baseline, delay, stress)
                    a, b = lookup[ka], lookup[kb]
                    delta = None
                    quantity = 0
                    if checks[ka].status == checks[kb].status == "VERIFIED":
                        if (a.net_cents is None or b.net_cents is None or not a.marks or not b.marks
                                or a.symbol != b.symbol
                                or a.marks[0].executed_quantity != b.marks[0].executed_quantity
                                or any(not session.start_ns <= m.ns < session.end_ns
                                       for row in (a, b) for m in row.marks)):
                            raise ValueError("matched path exposure or session mismatch")
                        quantity = a.marks[0].executed_quantity
                        delta = a.net_cents-b.net_cents
                    pairs.append(Pair(session.identity, labels[session.identity], delta, quantity))
                cells.append(_cell(arm, delay, stress, pairs, policy))
    values = (family, report.report_sha256, audited.report_sha256, tuple(cells))
    return Fragility(*values, stable_hash(("apex-fragility-v1", values)))
