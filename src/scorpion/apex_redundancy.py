"""Frozen-family strategy redundancy diagnostics on audited native paths.

Similarity is descriptive, not causal common-factor identification. Unknown
execution and unequal exposure prevent definitive equivalence.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations

from .apex_attestation import Claim, TrustKey, distinct_keys, verify
from .apex_futures import Plan, identifier, integer
from .apex_native import NS
from .apex_path_integrity import Integrity
from .apex_runner_native import RunnerReport, Session
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class Policy:
    sessions: tuple[Session, ...]
    arms: tuple[str, ...]
    clip_cents: int
    minimum_matched_sessions: int

    def __post_init__(self) -> None:
        if (not 2 <= len(self.sessions) <= 128 or not 2 <= len(self.arms) <= 16
                or self.arms != tuple(sorted(set(self.arms)))
                or len({s.identity for s in self.sessions}) != len(self.sessions)
                or any(a.end_ns > b.start_ns for a, b in zip(self.sessions, self.sessions[1:],
                                                            strict=False))):
            raise ValueError("bounded family or session roster")
        for arm in self.arms:
            identifier(arm)
        integer(self.clip_cents, 1, 100_000_000)
        integer(self.minimum_matched_sessions, 2, len(self.sessions))


@dataclass(frozen=True, slots=True)
class Pair:
    left: str
    right: str
    delay_ms: int
    stress_ticks: int
    eligible: int
    matched: int
    complete_sessions: int
    exact_path_matches: int
    signed_squared_session_correlation: Rational | None
    difference_lower_cents: Rational
    difference_upper_cents: Rational
    state: str


@dataclass(frozen=True, slots=True)
class Report:
    family_sha256: str
    runner_sha256: str
    integrity_sha256: str
    pairs: tuple[Pair, ...]
    report_sha256: str
    authority: str = "REDUNDANCY_RESEARCH_ONLY"
    establishes_future_correlation: bool = False
    authorizes_strategy_retirement: bool = False
    authorizes_orders: bool = False


def _corr(xs: list[int], ys: list[int]) -> Rational | None:
    n = len(xs)
    xx = n*sum(x*x for x in xs)-sum(xs)**2
    yy = n*sum(y*y for y in ys)-sum(ys)**2
    xy = n*sum(a*b for a, b in zip(xs, ys, strict=True))-sum(xs)*sum(ys)
    if not xx or not yy:
        return None
    return Rational.of(Fraction(xy*abs(xy), xx*yy))


def evaluate(plan: Plan, runner: RunnerReport, audit: Integrity, policy: Policy,
             seal: Claim, custodian: TrustKey, proof: Claim, researcher: TrustKey) -> Report:
    distinct_keys(custodian, researcher)
    family = stable_hash((stable_hash(plan), runner.policy_sha256, policy))
    verify(seal, custodian, "apex-redundancy-seal", "CUSTODIAN", family)
    verify(proof, researcher, "apex-redundancy-review", "RESEARCHER",
           stable_hash((family, runner.report_sha256, audit.report_sha256)))
    raw = (runner.plan_sha256, runner.admission_sha256, runner.policy_sha256, runner.paths)
    checked = (audit.runner_sha256, audit.capture_sha256, audit.cells, audit.verified,
               audit.unknown, audit.invalid, audit.status)
    if (runner.plan_sha256 != stable_hash(plan)
            or runner.report_sha256 != stable_hash(("apex-native-runners-v1", raw))
            or audit.report_sha256 != stable_hash(("apex-path-integrity-v1", checked))
            or audit.runner_sha256 != runner.report_sha256
            or audit.capture_sha256 != runner.admission_sha256 or audit.invalid
            or not seal.signed_ms < proof.signed_ms
            or proof.signed_ms*NS < policy.sessions[-1].end_ns):
        raise ValueError("audited family binding")
    signals = {s.identity: s for s in plan.signals}
    sessions = {i: s for s in policy.sessions for i in s.signals}
    if (set(sessions) != set(signals) or len(sessions) != sum(len(s.signals)
                                                            for s in policy.sessions)
            or any(s.kind != "DIRECTIONAL"
                   or not sessions[i].start_ns <= s.received_ms*NS < sessions[i].end_ns
                   for i, s in signals.items())):
        raise ValueError("full directional session roster")
    paths = {(p.signal, p.policy, p.delay_ms, p.stress_ticks): p for p in runner.paths}
    checks = {(c.signal, c.arm, c.delay_ms, c.stress_ticks): c for c in audit.cells}
    expected = {(i, a, d, t) for i in signals for a in policy.arms
                for d in plan.delays_ms for t in plan.stress_ticks}
    if (set(paths) != expected or set(checks) != expected or len(paths) != len(runner.paths)
            or len(checks) != len(audit.cells) or len(expected)*len(policy.arms) > 300_000):
        raise ValueError("complete family or work bound")
    rows = []
    cap = policy.clip_cents
    n = len(signals)
    for left, right in combinations(policy.arms, 2):
        for delay in plan.delays_ms:
            for stress in plan.stress_ticks:
                xs, ys = [], []
                matched = exact = difference = 0
                for session in policy.sessions:
                    sx = sy = 0
                    count = 0
                    for i in session.signals:
                        ka, kb = (i, left, delay, stress), (i, right, delay, stress)
                        a, b = paths[ka], paths[kb]
                        if checks[ka].status != "VERIFIED" or checks[kb].status != "VERIFIED":
                            continue
                        if (a.net_cents is None or b.net_cents is None or not a.marks or not b.marks
                                or a.symbol != b.symbol
                                or a.marks[0].executed_quantity != b.marks[0].executed_quantity
                                or any(not session.start_ns <= m.ns < session.end_ns
                                       for p in (a, b) for m in p.marks)):
                            continue
                        matched += 1
                        count += 1
                        exact += int(a.marks == b.marks and a.net_cents == b.net_cents)
                        difference += max(-cap, min(cap, a.net_cents-b.net_cents))
                        sx += max(-cap, min(cap, a.net_cents))
                        sy += max(-cap, min(cap, b.net_cents))
                    if count == len(session.signals):
                        xs.append(sx)
                        ys.append(sy)
                missing = n-matched
                correlation = (_corr(xs, ys) if not missing and len(xs) >=
                               policy.minimum_matched_sessions else None)
                state = ("INCOMPLETE_OR_UNEQUAL_EXPOSURE" if missing else
                         "OBSERVED_PATH_EQUIVALENCE" if exact == n else "DISTINCT_MODELED_PATHS")
                rows.append(Pair(left, right, delay, stress, n, matched, len(xs), exact,
                                 correlation, Rational.of(Fraction(difference-missing*cap, n)),
                                 Rational.of(Fraction(difference+missing*cap, n)), state))
    values = (family, runner.report_sha256, audit.report_sha256, tuple(rows))
    return Report(*values, stable_hash(("apex-redundancy-v1", values)))
