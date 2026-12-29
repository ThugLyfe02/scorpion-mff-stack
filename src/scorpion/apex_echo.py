"""Common-cohort latency/cost response surface; descriptive, not inferred decay."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

from .apex_evidence_envelope import ExactMean
from .apex_frontier import ARMS, FrontierReport, FrontierRow
from .apex_futures import ROOTS, Plan, integer
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class EchoPolicy:
    clip_cents: int

    def __post_init__(self) -> None:
        integer(self.clip_cents, 1, 100_000_000)


@dataclass(frozen=True, slots=True)
class ResponsePoint:
    delay_ms: int
    stress_ticks: int
    common_sum2: int | None
    common_delay_delta2: int | None
    common_cost_delta2: int | None
    common_interaction2: int | None
    matched_pairs: int
    pair_lower: ExactMean | None
    pair_upper: ExactMean | None


@dataclass(frozen=True, slots=True)
class Curve:
    root: str
    arm: str
    eligible: int
    common_count: int
    common_signal_sha256: str
    points: tuple[ResponsePoint, ...]
    first_observed_half_delay_ms: int | None
    nonmonotone_zero_stress: bool | None


@dataclass(frozen=True, slots=True)
class EchoReport:
    frontier_sha256: str
    policy_sha256: str
    curves: tuple[Curve, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    authorizes_orders: bool = False
    authorizes_promotion: bool = False
    establishes_statistical_decay: bool = False


def _validate(plan: Plan, report: FrontierReport) -> dict[
    tuple[str, str, int, int, str], FrontierRow
]:
    if report.plan_sha256 != stable_hash(plan):
        raise ValueError("echo plan mismatch")
    material = (report.plan_sha256, report.tape_sha256, report.policy_sha256, report.rows)
    if report.report_sha256 != stable_hash(("apex-frontier-v1", material)):
        raise ValueError("echo frontier digest")
    signals = {s.identity: s for s in plan.signals}
    expected = {(s.identity, root, delay, stress, arm)
                for s in plan.signals for root in ROOTS[s.underlying]
                for delay, stress, arm in product(plan.delays_ms, plan.stress_ticks, ARMS)}
    lookup: dict[tuple[str, str, int, int, str], FrontierRow] = {}
    for r in report.rows:
        key = (r.signal, r.root, r.delay_ms, r.stress_ticks, r.arm)
        if key not in expected or key in lookup:
            raise ValueError("echo roster")
        s = signals[r.signal]
        if (r.fixed_end_ms != s.received_ms+plan.horizon_ms
                or r.side != (-s.side if r.arm == "REVERSE" else s.side)
                or (r.status == "NON_DIRECTIONAL") != (s.kind != "DIRECTIONAL")
                or (r.status == "MODELED") != (r.economics is not None)):
            raise ValueError("echo row semantics")
        lookup[key] = r
    if set(lookup) != expected:
        raise ValueError("echo incomplete roster")
    return lookup


def analyze_echo(plan: Plan, report: FrontierReport, policy: EchoPolicy) -> EchoReport:
    """Keep a shared cohort across every delay/stress cell per instrument/arm.

    Alongside conditional common-cohort estimates, report full-roster clipped
    pair envelopes. Never infer a half-life from a fitted or incomplete curve.
    """
    lookup = _validate(plan, report)
    curves: list[Curve] = []
    grid = tuple(product(plan.delays_ms, plan.stress_ticks))
    cap = 2*policy.clip_cents
    for underlying, roots in ROOTS.items():
        ids = tuple(s.identity for s in plan.signals
                    if s.underlying == underlying and s.kind == "DIRECTIONAL")
        if not ids:
            continue
        for root, arm in product(roots, ARMS):
            def row_value(signal: str, delay: int, stress: int,
                          current_root: str = root, current_arm: str = arm) -> int | None:
                return lookup[(signal, current_root, delay, stress, current_arm)].net2

            common = tuple(s for s in ids if all(row_value(s, d, c) is not None for d, c in grid))
            sums: dict[tuple[int, int], int] = {}
            for delay, stress in grid:
                values = [row_value(s, delay, stress) for s in common]
                sums[(delay, stress)] = sum(v for v in values if v is not None)
            points = []
            for delay, stress in grid:
                observed = 0
                clipped_sum = 0
                for s in ids:
                    left, right = row_value(s, delay, stress), row_value(s, 0, stress)
                    if left is None or right is None:
                        continue
                    observed += 1
                    clipped_sum += max(-cap, min(cap, left-right))
                missing = len(ids)-observed
                total = sums[(delay, stress)]
                delay_delta = total-sums[(0, stress)]
                cost_delta = total-sums[(delay, 0)]
                interaction = total-sums[(0, stress)]-sums[(delay, 0)]+sums[(0, 0)]
                points.append(ResponsePoint(
                    delay, stress, total if common else None, delay_delta if common else None,
                    cost_delta if common else None, interaction if common else None, observed,
                    ExactMean(clipped_sum-missing*cap, len(ids)),
                    ExactMean(clipped_sum+missing*cap, len(ids)),
                ))
            base = sums[(0, 0)]
            values_ts = [sums[(d, 0)] for d in plan.delays_ms]
            nonmonotone = any(b>a for a, b in zip(values_ts, values_ts[1:], strict=False))
            crossing = next((d for d in plan.delays_ms[1:] if 2*sums[(d, 0)] <= base), None)
            curves.append(Curve(root, arm, len(ids), len(common), stable_hash(common),
                                tuple(points), crossing if common and base>0 else None,
                                nonmonotone if common else None))
    material = (report.report_sha256, stable_hash(policy), tuple(curves))
    return EchoReport(*material, stable_hash(("apex-echo-v1", material)))
