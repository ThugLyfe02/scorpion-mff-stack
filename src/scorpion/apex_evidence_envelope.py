"""Finite-roster missingness and concentration diagnostics for APEX.

Bounds are for an explicitly clipped matched contrast, not raw return, future
risk, confidence intervals, or proof of alpha. UTC-day deletion is descriptive.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

from .apex_frontier import ARMS, FrontierReport, FrontierRow
from .apex_futures import ROOTS, Plan, integer
from .provenance import stable_hash

_DAY_MS = 86_400_000


@dataclass(frozen=True, slots=True)
class EnvelopePolicy:
    clip_cents: int
    minimum_utc_days: int

    def __post_init__(self) -> None:
        integer(self.clip_cents, 1, 100_000_000)
        integer(self.minimum_utc_days, 2, 366)


@dataclass(frozen=True, slots=True)
class ExactMean:
    numerator2: int
    denominator: int


@dataclass(frozen=True, slots=True)
class Contrast:
    root: str
    arm: str
    delay_ms: int
    stress_ticks: int
    comparator: str
    roster: int
    out_of_scope: int
    eligible: int
    matched: int
    unknown: int
    clipped: int
    raw_matched_sum2: int | None
    lower: ExactMean | None
    upper: ExactMean | None
    utc_days: int
    matched_utc_days: int
    worst_leave_day_out_lower: ExactMean | None
    disposition: str


@dataclass(frozen=True, slots=True)
class EnvelopeReport:
    frontier_sha256: str
    policy_sha256: str
    contrasts: tuple[Contrast, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False
    is_statistical_inference: bool = False


@dataclass(frozen=True, slots=True)
class Pair:
    day: int
    eligible: bool
    left2: int | None
    right2: int | None


def _summary(key: tuple[str, str, int, int, str], rows: list[Pair],
             policy: EnvelopePolicy) -> Contrast:
    cap = 2 * policy.clip_cents
    count = matched = clipped = raw_sum = known_sum = 0
    day_counts: dict[int, int] = defaultdict(int)
    day_matched: dict[int, int] = defaultdict(int)
    day_sum: dict[int, int] = defaultdict(int)
    for row in rows:
        if not row.eligible:
            continue
        count += 1
        day_counts[row.day] += 1
        if row.left2 is None or row.right2 is None:
            continue
        matched += 1
        day_matched[row.day] += 1
        raw = row.left2 - row.right2
        reduced = max(-cap, min(cap, raw))
        clipped += int(reduced != raw)
        raw_sum += raw
        known_sum += reduced
        day_sum[row.day] += reduced
    unknown = count - matched
    lower = ExactMean(known_sum - unknown * cap, count) if count else None
    upper = ExactMean(known_sum + unknown * cap, count) if count else None
    # Delete each whole observed or missing UTC-day cluster in turn, preserving
    # the worst-case treatment of all remaining missing pairs.
    candidates: list[ExactMean] = []
    for day, size in day_counts.items():
        remaining = count - size
        if not remaining:
            continue
        missing = unknown - (size - day_matched.get(day, 0))
        candidates.append(ExactMean(known_sum - day_sum.get(day, 0) - missing * cap, remaining))
    worst = min(candidates, key=lambda x: Fraction(x.numerator2, x.denominator),
                default=None)
    if not count:
        status = "NO_DIRECTIONAL_SCOPE"
    elif len(day_matched) < policy.minimum_utc_days:
        status = "INSUFFICIENT_MATCHED_DAYS"
    elif lower is None or lower.numerator2 <= 0:
        status = "NONPOSITIVE_OR_MISSINGNESS_SENSITIVE"
    elif worst is None or worst.numerator2 <= 0:
        status = "UTC_DAY_CONCENTRATED"
    else:
        status = "POSITIVE_CLIPPED_DESCRIPTIVE_LOWER"
    return Contrast(*key, len(rows), len(rows) - count, count, matched, unknown, clipped,
                    raw_sum if matched else None, lower, upper, len(day_counts),
                    len(day_matched), worst, status)


def evaluate_envelope(plan: Plan, frontier: FrontierReport,
                      policy: EnvelopePolicy) -> EnvelopeReport:
    """Compare matched arms, preserve unknown pairs, no significance or promotion."""
    if frontier.plan_sha256 != stable_hash(plan):
        raise ValueError("frontier plan mismatch")
    material = (frontier.plan_sha256, frontier.tape_sha256, frontier.policy_sha256,
                frontier.rows)
    if frontier.report_sha256 != stable_hash(("apex-frontier-v1", material)):
        raise ValueError("frontier digest mismatch")
    signals = {s.identity: s for s in plan.signals}
    expected = {(s.identity, root, delay, stress, arm)
                for s in plan.signals for root in ROOTS[s.underlying]
                for delay in plan.delays_ms for stress in plan.stress_ticks for arm in ARMS}
    lookup: dict[tuple[str, str, int, int, str], FrontierRow] = {}
    for row in frontier.rows:
        key = (row.signal, row.root, row.delay_ms, row.stress_ticks, row.arm)
        if key in lookup or key not in expected:
            raise ValueError("unexpected or duplicate frontier row")
        s = signals[row.signal]
        if (row.fixed_end_ms != s.received_ms + plan.horizon_ms
                or row.side != (-s.side if row.arm == "REVERSE" else s.side)
                or (row.status == "MODELED") != (row.economics is not None)
                or (row.status == "NON_DIRECTIONAL") != (s.kind != "DIRECTIONAL")):
            raise ValueError("frontier row semantics")
        lookup[key] = row
    if set(lookup) != expected:
        raise ValueError("incomplete frontier roster")
    groups: dict[tuple[str, str, int, int, str], list[Pair]] = defaultdict(list)
    for row in frontier.rows:
        s = signals[row.signal]
        day = s.received_ms // _DAY_MS
        eligible = s.kind == "DIRECTIONAL"

        def add(comparator: str, left: FrontierRow, right: FrontierRow,
                current: FrontierRow = row, utc_day: int = day,
                in_scope: bool = eligible) -> None:
            key2 = (current.root, current.arm, current.delay_ms, current.stress_ticks, comparator)
            groups[key2].append(Pair(utc_day, in_scope, left.net2, right.net2))

        immediate = lookup[(row.signal, row.root, row.delay_ms, row.stress_ticks, "IMMEDIATE")]
        zero_delay = lookup[(row.signal, row.root, 0, row.stress_ticks, row.arm)]
        zero_stress = lookup[(row.signal, row.root, row.delay_ms, 0, row.arm)]
        if row.arm == "REVERSE":
            # Sign convention: actual thesis minus reversed thesis.
            add("THESIS_MINUS_REVERSE", immediate, row)
        elif row.arm != "IMMEDIATE":
            add("ARM_MINUS_IMMEDIATE", row, immediate)
        if row.delay_ms:
            add("DELAY_MINUS_ZERO", row, zero_delay)
        if row.stress_ticks:
            add("STRESS_MINUS_ZERO", row, zero_stress)
        if row.root.startswith("M"):
            mini = lookup[(row.signal, row.root[1:], row.delay_ms, row.stress_ticks, row.arm)]
            add("MICRO_MINUS_MINI", row, mini)
    contrasts = tuple(_summary(key, pairs, policy) for key, pairs in sorted(groups.items()))
    final = (frontier.report_sha256, stable_hash(policy), contrasts)
    return EnvelopeReport(*final, stable_hash(("apex-envelope-v1", final)))
