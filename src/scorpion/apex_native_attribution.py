"""Matched native runner factorial contrasts, not causal effect estimates.

Same signal, contract quantity, stress and fixed horizon; all four cells must
exist. Keep uncertainty bounds for the full roster rather than dropping
unfavorable missing executions. Amounts in integer cents.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_futures import Plan, identifier, integer
from .apex_runner_native import RunnerReport
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class FactorialPolicy:
    baseline: str
    candidate: str
    immediate_ms: int
    delayed_ms: int
    clip_cents: int

    def __post_init__(self) -> None:
        identifier(self.baseline)
        identifier(self.candidate)
        if self.baseline == self.candidate:
            raise ValueError("distinct strategies")
        integer(self.immediate_ms, 0, 120_000)
        integer(self.delayed_ms, self.immediate_ms+1, 120_000)
        integer(self.clip_cents, 1, 100_000_000)


@dataclass(frozen=True, slots=True)
class Contrast:
    name: str
    matched: int
    complete_sum_cents: int
    full_cohort_clipped_lower: Rational
    full_cohort_clipped_upper: Rational


@dataclass(frozen=True, slots=True)
class FactorialCell:
    stress_ticks: int
    eligible: int
    complete_four_way: int
    baseline_immediate_net_cents: int
    candidate_delayed_net_cents: int
    delay: Contrast
    exit_policy: Contrast
    interaction: Contrast
    combined: Contrast


@dataclass(frozen=True, slots=True)
class FactorialReport:
    runner_sha256: str
    policy_sha256: str
    cells: tuple[FactorialCell, ...]
    report_sha256: str
    authority: str = "DESCRIPTIVE_RESEARCH_ONLY"
    identifies_causal_effects: bool = False
    authorizes_orders: bool = False


def attribute(plan: Plan, report: RunnerReport, policy: FactorialPolicy) -> FactorialReport:
    raw = (report.plan_sha256, report.admission_sha256, report.policy_sha256, report.paths)
    if (report.plan_sha256 != stable_hash(plan)
            or report.report_sha256 != stable_hash(("apex-native-runners-v1", raw))
            or not {policy.immediate_ms, policy.delayed_ms} <= set(plan.delays_ms)):
        raise ValueError("factorial plan or report binding")
    roster = {(r.signal, r.policy, r.delay_ms, r.stress_ticks): r for r in report.paths}
    if len(roster) != len(report.paths):
        raise ValueError("duplicate execution cell")
    signals = tuple(s for s in plan.signals if s.kind == "DIRECTIONAL")
    if not signals:
        raise ValueError("directional roster required")
    n = len(signals)
    cells: list[FactorialCell] = []
    for stress in plan.stress_ticks:
        sums = [0, 0, 0, 0]
        clipped = [0, 0, 0, 0]
        matched = baseline = candidate = 0
        for signal in signals:
            keys = ((signal.identity, policy.baseline, policy.immediate_ms, stress),
                    (signal.identity, policy.baseline, policy.delayed_ms, stress),
                    (signal.identity, policy.candidate, policy.immediate_ms, stress),
                    (signal.identity, policy.candidate, policy.delayed_ms, stress))
            if any(k not in roster for k in keys):
                raise ValueError("missing factorial cell")
            rows = tuple(roster[k] for k in keys)
            if len({r.symbol for r in rows}) != 1:
                raise ValueError("unmatched dated exposure")
            if any(r.net_cents is None or r.state != "MODELED" for r in rows):
                continue
            # Quantity must match in all four realized paths.
            if (any(not r.marks for r in rows)
                    or len({r.marks[0].executed_quantity for r in rows}) != 1):
                raise ValueError("unmatched execution quantity")
            a, b, c, d = (int(r.net_cents or 0) for r in rows)
            effects = (b-a, c-a, d-b-c+a, d-a)
            if sum(effects[:3]) != effects[3]:
                raise AssertionError("factorial identity")
            matched += 1
            baseline += a
            candidate += d
            for i, effect in enumerate(effects):
                sums[i] += effect
                clipped[i] += max(-policy.clip_cents, min(policy.clip_cents, effect))
        missing = n-matched
        bounds = tuple(Contrast(name, matched, sums[i],
                                Rational.of(Fraction(clipped[i]-missing*policy.clip_cents, n)),
                                Rational.of(Fraction(clipped[i]+missing*policy.clip_cents, n)))
                       for i, name in enumerate(("DELAY", "EXIT_POLICY", "INTERACTION", "COMBINED")))
        cells.append(FactorialCell(stress, n, matched, baseline, candidate, *bounds))
    material = (report.report_sha256, stable_hash(policy), tuple(cells))
    return FactorialReport(*material, stable_hash(("apex-native-factorial-v1", material)))
