"""Predeclared session sign challenges and delay-decay bounds.

A finite-roster diagnostic. Sign-test probabilities are conditional on an
independence and symmetric-sign null for the chosen blocks; neither is
established by this module. No strategy promotion, sizing, or order authority.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
from math import comb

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
    baseline: str
    candidates: tuple[str, ...]
    clip_cents: int
    block_sizes: tuple[int, ...]
    minimum_nonzero_blocks: int

    def __post_init__(self) -> None:
        identifier(self.baseline)
        if (not 2 <= len(self.sessions) <= 128 or not 1 <= len(self.candidates) <= 16
                or self.candidates != tuple(sorted(set(self.candidates)))
                or self.baseline in self.candidates
                or len({s.identity for s in self.sessions}) != len(self.sessions)
                or any(not s.signals for s in self.sessions)
                or any(a.end_ns > b.start_ns for a, b in zip(self.sessions, self.sessions[1:],
                                                            strict=False))
                or not 1 <= len(self.block_sizes) <= 8
                or self.block_sizes != tuple(sorted(set(self.block_sizes)))
                or self.block_sizes[0] != 1):
            raise ValueError("challenger family")
        for arm in self.candidates:
            identifier(arm)
        for size in self.block_sizes:
            integer(size, 1, len(self.sessions))
        integer(self.clip_cents, 1, 100_000_000)
        integer(self.minimum_nonzero_blocks, 2, len(self.sessions))


@dataclass(frozen=True, slots=True)
class Bounds:
    group: str
    count: int
    known: int
    lower: Rational
    upper: Rational


@dataclass(frozen=True, slots=True)
class Challenge:
    arm: str
    delay_ms: int
    stress_ticks: int
    block_size: int
    blocks: int
    positive_blocks: int
    negative_blocks: int
    zero_blocks: int
    incomplete_blocks: int
    raw_p: Rational | None
    holm_p: Rational
    blocker: str | None


@dataclass(frozen=True, slots=True)
class DelayCell:
    arm: str
    delay_ms: int
    stress_ticks: int
    bounds: Bounds
    underlying_bounds: tuple[Bounds, ...]


@dataclass(frozen=True, slots=True)
class Decay:
    arm: str
    stress_ticks: int
    first_possible_half_grid_ms: int | None
    first_certain_half_grid_ms: int | None
    status: str


@dataclass(frozen=True, slots=True)
class Report:
    family_sha256: str
    runner_sha256: str
    audit_sha256: str
    challenges: tuple[Challenge, ...]
    delay_cells: tuple[DelayCell, ...]
    decay: tuple[Decay, ...]
    report_sha256: str
    authority: str = "CONDITIONAL_RESEARCH_ONLY"
    establishes_null_assumptions: bool = False
    establishes_alpha_half_life: bool = False
    authorizes_promotion: bool = False
    authorizes_orders: bool = False


def sign_tail(positive: int, negative: int) -> Fraction:
    """Exact conditional one-sided sign tail; zero blocks excluded."""
    integer(positive, 0, 128)
    integer(negative, 0, 128-positive)
    n = positive+negative
    return Fraction(sum(comb(n, k) for k in range(positive, n+1)), 2**n)


def holm(values: tuple[Fraction, ...]) -> tuple[Fraction, ...]:
    """Familywise step-down adjustment including abstained tests as p=1."""
    indexed = sorted(enumerate(values), key=lambda x: (x[1], x[0]))
    result = [Fraction(1)]*len(values)
    running = Fraction(0)
    for rank, (i, p) in enumerate(indexed):
        if not 0 <= p <= 1:
            raise ValueError("probability")
        running = max(running, min(Fraction(1), (len(values)-rank)*p))
        result[i] = running
    return tuple(result)


def _bounds(group: str, values: list[int | None], cap: int) -> Bounds:
    known = [v for v in values if v is not None]
    missing = len(values)-len(known)
    total = sum(known)
    return Bounds(group, len(values), len(known),
                  Rational.of(Fraction(total-missing*cap, len(values))),
                  Rational.of(Fraction(total+missing*cap, len(values))))


def evaluate(plan: Plan, runner: RunnerReport, audit: Integrity, policy: Policy,
             seal: Claim, custodian: TrustKey, proof: Claim, researcher: TrustKey) -> Report:
    distinct_keys(custodian, researcher)
    family = stable_hash((stable_hash(plan), runner.policy_sha256, policy))
    verify(seal, custodian, "apex-challenger-seal", "CUSTODIAN", family)
    verify(proof, researcher, "apex-challenger-review", "RESEARCHER",
           stable_hash((family, runner.report_sha256, audit.report_sha256)))
    raw = (runner.plan_sha256, runner.admission_sha256, runner.policy_sha256, runner.paths)
    checked = (audit.runner_sha256, audit.capture_sha256, audit.cells, audit.verified,
               audit.unknown, audit.invalid, audit.status)
    if (runner.plan_sha256 != stable_hash(plan)
            or runner.report_sha256 != stable_hash(("apex-native-runners-v1", raw))
            or audit.report_sha256 != stable_hash(("apex-path-integrity-v1", checked))
            or audit.runner_sha256 != runner.report_sha256
            or audit.capture_sha256 != runner.admission_sha256 or audit.invalid
            or not seal.signed_ms*NS < policy.sessions[0].start_ns
            or proof.signed_ms*NS < policy.sessions[-1].end_ns
            or 0 not in plan.delays_ms):
        raise ValueError("sealed audited challenger family")
    signals = {s.identity: s for s in plan.signals}
    sessions = {i: s for s in policy.sessions for i in s.signals}
    if (set(sessions) != set(signals) or len(sessions) != sum(len(s.signals)
                                                            for s in policy.sessions)
            or any(s.kind != "DIRECTIONAL"
                   or not sessions[i].start_ns <= s.received_ms*NS < sessions[i].end_ns
                   for i, s in signals.items())):
        raise ValueError("complete session roster")
    paths = {(p.signal, p.policy, p.delay_ms, p.stress_ticks): p for p in runner.paths}
    checks = {(c.signal, c.arm, c.delay_ms, c.stress_ticks): c for c in audit.cells}
    expected = {(i, a, d, t) for i in signals for a in (*policy.candidates, policy.baseline)
                for d in plan.delays_ms for t in plan.stress_ticks}
    if (set(paths) != expected or set(checks) != expected or len(paths) != len(runner.paths)
            or len(checks) != len(audit.cells) or len(expected)*len(policy.block_sizes) > 300_000):
        raise ValueError("complete challenger work roster")

    def contrast(i: str, arm: str, delay: int, stress: int) -> int | None:
        ka, kb = (i, arm, delay, stress), (i, policy.baseline, delay, stress)
        a, b = paths[ka], paths[kb]
        if (checks[ka].status != "VERIFIED" or checks[kb].status != "VERIFIED"
                or a.net_cents is None or b.net_cents is None or not a.marks or not b.marks
                or a.symbol != b.symbol
                or a.marks[0].executed_quantity != b.marks[0].executed_quantity
                or any(not sessions[i].start_ns <= m.ns < sessions[i].end_ns
                       for p in (a, b) for m in p.marks)):
            return None
        # Fixed exposure across delay cells; missing baseline delay means no comparison.
        for p in (a, b):
            k0 = (i, p.policy, 0, stress)
            zero = paths[k0]
            if (checks[k0].status != "VERIFIED" or not zero.marks or p.symbol != zero.symbol
                    or zero.marks[0].executed_quantity != p.marks[0].executed_quantity):
                return None
        return max(-policy.clip_cents, min(policy.clip_cents, a.net_cents-b.net_cents))


    challenges: list[Challenge] = []
    cells: list[DelayCell] = []
    decay: list[Decay] = []
    for arm in policy.candidates:
        for stress in plan.stress_ticks:
            curve = []
            for delay in plan.delays_ms:
                vals = {i: contrast(i, arm, delay, stress) for i in signals}
                total = _bounds("ALL", list(vals.values()), policy.clip_cents)
                roots = tuple(_bounds(root, [v for i, v in vals.items()
                                             if signals[i].underlying == root], policy.clip_cents)
                              for root in sorted({s.underlying for s in signals.values()}))
                cells.append(DelayCell(arm, delay, stress, total, roots))
                curve.append((delay, total))
                for size in policy.block_sizes:
                    blocks = [policy.sessions[j:j+size]
                              for j in range(0, len(policy.sessions), size)]
                    signs = []
                    for block in blocks:
                        group = [vals[i] for s in block for i in s.signals]
                        signs.append(None if any(v is None for v in group)
                                     else sum(v for v in group if v is not None))
                    pos = sum(v is not None and v > 0 for v in signs)
                    neg = sum(v is not None and v < 0 for v in signs)
                    zero = signs.count(0)
                    unknown = signs.count(None)
                    blocker = ("INCOMPLETE_BLOCKS" if unknown else
                               "INSUFFICIENT_NONZERO_BLOCKS"
                               if pos+neg < policy.minimum_nonzero_blocks else None)
                    p = sign_tail(pos, neg) if blocker is None else None
                    challenges.append(Challenge(arm, delay, stress, size, len(blocks), pos, neg,
                                                zero, unknown, Rational.of(p) if p is not None
                                                else None, Rational.of(Fraction(1)), blocker))
            baseline = next(b for d, b in curve if d == 0)
            lo = Fraction(baseline.lower.numerator, baseline.lower.denominator)
            hi = Fraction(baseline.upper.numerator, baseline.upper.denominator)
            possible = certain = None
            if lo > 0:
                for d, b in sorted(curve, key=lambda x: x[0]):
                    if d == 0:
                        continue
                    if possible is None and Fraction(b.lower.numerator, b.lower.denominator) <= hi/2:
                        possible = d
                    if certain is None and Fraction(b.upper.numerator, b.upper.denominator) <= lo/2:
                        certain = d
            decay.append(Decay(arm, stress, possible, certain,
                               "GRID_DIAGNOSTIC_ONLY" if lo > 0 else "NO_POSITIVE_BASELINE_BOUND"))
    adjusted = holm(tuple(Fraction(c.raw_p.numerator, c.raw_p.denominator)
                          if c.raw_p is not None else Fraction(1) for c in challenges))
    final = tuple(replace(c, holm_p=Rational.of(p))
                  for c, p in zip(challenges, adjusted, strict=True))
    values = (family, runner.report_sha256, audit.report_sha256, final, tuple(cells), tuple(decay))
    return Report(*values, stable_hash(("apex-challenger-v1", values)))
