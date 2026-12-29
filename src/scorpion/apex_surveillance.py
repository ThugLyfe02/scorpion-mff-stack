"""Frozen forward-campaign degradation surveillance and conditional e-process.

A mixture of fixed bounded bets is valid only under the declared conditional
mean null on session-level clipped adverse contrasts. This code does not
establish that null, data authenticity, or statistical significance in actual
markets. All alerts are advisory and never activate or suspend a trading venue.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import identifier, integer
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class SessionRoster:
    identity: str
    start_ms: int
    end_ms: int
    evidence_due_ms: int
    signal_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        identifier(self.identity)
        integer(self.start_ms, 1, MAX_MS-2)
        integer(self.end_ms, self.start_ms+1, MAX_MS-1)
        integer(self.evidence_due_ms, self.end_ms+1, MAX_MS)
        if (not 1 <= len(self.signal_ids) <= 2000
                or self.signal_ids != tuple(sorted(set(self.signal_ids)))):
            raise ValueError("session roster")
        for value in self.signal_ids:
            identifier(value)


@dataclass(frozen=True, slots=True)
class SurveillancePolicy:
    strategy_sha256: str
    baseline_sha256: str
    clip_cents: int
    alpha_bps: int
    missing_limit_bps: int
    rolling_sessions: int
    adverse_contrast_limit_cents: int

    def __post_init__(self) -> None:
        digest(self.strategy_sha256)
        digest(self.baseline_sha256)
        if self.strategy_sha256 == self.baseline_sha256:
            raise ValueError("distinct strategies required")
        integer(self.clip_cents, 1, 100_000_000)
        integer(self.alpha_bps, 1, 9999)
        integer(self.missing_limit_bps, 0, 10_000)
        integer(self.rolling_sessions, 2, 256)
        integer(self.adverse_contrast_limit_cents, 0, self.clip_cents)


@dataclass(frozen=True, slots=True)
class Pair:
    signal: str
    candidate_cents: int | None
    baseline_cents: int | None

    def __post_init__(self) -> None:
        identifier(self.signal)
        for value in (self.candidate_cents, self.baseline_cents):
            if value is not None:
                integer(value, -10**12, 10**12)


@dataclass(frozen=True, slots=True)
class SessionEvidence:
    campaign_sha256: str
    session: str
    pairs: tuple[Pair, ...]
    source_sha256: str
    status: str

    def __post_init__(self) -> None:
        digest(self.campaign_sha256)
        identifier(self.session)
        digest(self.source_sha256)
        if self.status not in ("RECONCILED", "MISSING_OR_UNRECONCILED"):
            raise ValueError("evidence state")
        if self.status != "RECONCILED" and any(
            r.candidate_cents is not None or r.baseline_cents is not None for r in self.pairs
        ):
            raise ValueError("unreconciled session cannot assert returns")


@dataclass(frozen=True, slots=True)
class SignedSession:
    evidence: SessionEvidence
    claim: Claim


@dataclass(frozen=True, slots=True)
class MonitorPoint:
    session: str
    matched: int
    unknown: int
    adverse_lower: Rational
    adverse_upper: Rational
    mixture_wealth: Rational
    rolling_lower: Rational | None
    rolling_upper: Rational | None
    alerts: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MonitorReport:
    campaign_sha256: str
    evidence_sha256: str
    reviewed_ms: int
    points: tuple[MonitorPoint, ...]
    overdue_sessions: tuple[str, ...]
    first_alert: str | None
    disposition: str
    report_sha256: str
    authority: str = "ADVISORY_RESEARCH_ONLY"
    conditional_assumptions_verified: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False
    authorizes_venue_suspension: bool = False


def monitor(roster: tuple[SessionRoster, ...], policy: SurveillancePolicy,
            seal: Claim, custodian: TrustKey, sessions: tuple[SignedSession, ...],
            observer: TrustKey, now_ms: int) -> MonitorReport:
    distinct_keys(custodian, observer)
    integer(now_ms, 1, MAX_MS)
    if not 1 <= len(roster) <= 256 or len(sessions) > len(roster):
        raise ValueError("monitor roster bound")
    if len({r.identity for r in roster}) != len(roster):
        raise ValueError("duplicate session identity")
    all_ids = [v for r in roster for v in r.signal_ids]
    if len(set(all_ids)) != len(all_ids) or len(all_ids) > 100_000:
        raise ValueError("overlapping or oversized signal roster")
    if any(a.end_ms > b.start_ms or a.evidence_due_ms > b.evidence_due_ms
           for a, b in zip(roster, roster[1:], strict=False)):
        raise ValueError("overlapping or nonchronological sessions")
    campaign = stable_hash((roster, policy))
    verify(seal, custodian, "apex-surveillance-seal", "CUSTODIAN", campaign)
    if seal.signed_ms >= roster[0].start_ms or seal.signed_ms > now_ms:
        raise ValueError("monitor not presealed")
    weights = (Fraction(1, 4), Fraction(1, 2), Fraction(3, 4))
    wealth = [Fraction(1) for _ in weights]
    bounds: list[tuple[Fraction, Fraction]] = []
    points: list[MonitorPoint] = []
    first = None
    prior_claim = seal.signed_ms
    for expected, signed in zip(roster, sessions, strict=False):
        e, claim = signed.evidence, signed.claim
        if (e.campaign_sha256 != campaign or e.session != expected.identity
                or not expected.end_ms <= claim.signed_ms <= now_ms
                or claim.signed_ms <= prior_claim
                or tuple(sorted(r.signal for r in e.pairs)) != expected.signal_ids):
            raise ValueError("nonprefix, missing or unbound session evidence")
        prior_claim = claim.signed_ms
        verify(claim, observer, "apex-surveillance-session", "PAPER_OBSERVER", stable_hash(e))
        matched = total = 0
        for r in e.pairs:
            if r.candidate_cents is None or r.baseline_cents is None:
                continue
            matched += 1
            total += max(-policy.clip_cents, min(policy.clip_cents,
                                                 r.baseline_cents-r.candidate_cents))
        n = len(expected.signal_ids)
        missing = n-matched
        lower = Fraction(total-missing*policy.clip_cents, n)
        upper = Fraction(total+missing*policy.clip_cents, n)
        bounds.append((lower, upper))
        # Conservative missing pairs contribute the lowest possible adverse
        # contrast, not evidence of decay. Missingness has a separate alarm.
        x = lower/policy.clip_cents
        wealth = [w*(1+bet*x) for w, bet in zip(wealth, weights, strict=True)]
        mixture = sum(wealth, Fraction())/len(wealth)
        alerts: set[str] = set()
        if missing*10_000 > n*policy.missing_limit_bps:
            alerts.add("MISSINGNESS_LIMIT")
        if e.status != "RECONCILED":
            alerts.add("UNRECONCILED_SESSION")
        if claim.signed_ms > expected.evidence_due_ms:
            alerts.add("LATE_SESSION_EVIDENCE")
        if mixture >= Fraction(10_000, policy.alpha_bps):
            alerts.add("CONDITIONAL_DECAY_E_THRESHOLD")
        rolling_low = rolling_high = None
        if len(bounds) >= policy.rolling_sessions:
            window = bounds[-policy.rolling_sessions:]
            rolling_low = sum((v[0] for v in window), Fraction())/len(window)
            rolling_high = sum((v[1] for v in window), Fraction())/len(window)
            if rolling_low > policy.adverse_contrast_limit_cents:
                alerts.add("ROBUST_ROLLING_ADVERSE_CONTRAST")
        if alerts and first is None:
            first = expected.identity
        points.append(MonitorPoint(expected.identity, matched, missing, Rational.of(lower),
                                   Rational.of(upper), Rational.of(mixture),
                                   Rational.of(rolling_low) if rolling_low is not None else None,
                                   Rational.of(rolling_high) if rolling_high is not None else None,
                                   tuple(sorted(alerts))))
    overdue = tuple(r.identity for r in roster[len(sessions):] if r.evidence_due_ms < now_ms)
    if overdue and first is None:
        first = overdue[0]
    state = ("SUSPENSION_REVIEW_REQUESTED" if first else
             "COMPLETE_NO_DECLARED_ALERT" if len(sessions) == len(roster) else "AWAITING_EVIDENCE")
    material = (campaign, stable_hash((seal, sessions)), now_ms, tuple(points), overdue, first, state)
    return MonitorReport(*material, stable_hash(("apex-surveillance-v1", material)))
