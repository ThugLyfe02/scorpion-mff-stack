"""Fixed-grid cross-index price-discovery diagnostics using receipt-causal books.

Descriptive signed lag correlations on aligned observations. No causal price
discovery, statistical significance, trading decision, or lead-time guarantee.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction

from .apex_futures import Plan, integer
from .apex_native import MAX_NS, NativeAdmission, NativePolicy
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class LagPolicy:
    start_ns: int
    end_ns: int
    interval_ns: int
    max_lag_steps: int
    min_pairs: int

    def __post_init__(self) -> None:
        integer(self.start_ns, 1, MAX_NS-1)
        integer(self.end_ns, self.start_ns+1, MAX_NS)
        integer(self.interval_ns, 1, 60_000_000_000)
        integer(self.max_lag_steps, 1, 20)
        integer(self.min_pairs, 4, 256)
        if not 8 <= (self.end_ns-self.start_ns)//self.interval_ns <= 256:
            raise ValueError("bounded fixed grid")


@dataclass(frozen=True, slots=True)
class LagCell:
    lag_steps: int
    eligible: int
    matched: int
    covariance: Rational | None
    signed_r_squared: Rational | None
    sign_agreement_bps: int | None
    status: str


@dataclass(frozen=True, slots=True)
class LagReport:
    admission_sha256: str
    policy_sha256: str
    nq_symbol: str
    es_symbol: str
    cells: tuple[LagCell, ...]
    report_sha256: str
    authority: str = "DESCRIPTIVE_RESEARCH_ONLY"
    establishes_causal_lead_lag: bool = False
    authorizes_orders: bool = False


def measure(plan: Plan, capture: NativeAdmission, native: NativePolicy, p: LagPolicy,
            nq_symbol: str, es_symbol: str) -> LagReport:
    material = (capture.contract_sha256, capture.records_sha256, capture.review_sha256,
                capture.audits)
    if (capture.contract_sha256 != stable_hash(plan.contracts)
            or capture.report_sha256 != stable_hash(("apex-native-admission-v1", material))):
        raise ValueError("lag capture binding")
    registry = {c.symbol: c for c in plan.contracts}
    if (nq_symbol not in registry or es_symbol not in registry
            or registry[nq_symbol].root != "NQ" or registry[es_symbol].root != "ES"
            or nq_symbol[2:] != es_symbol[2:]):
        raise ValueError("matched dated NQ/ES roots")
    grid = tuple(range(p.start_ns, p.end_ns+1, p.interval_ns))

    def prices(symbol: str) -> list[int | None]:
        # Single continuous admitted segment required; do not bridge gaps/rolls.
        matching = [a for a in capture.audits if a.segment.symbol == symbol
                    and not a.blockers and a.snapshots
                    and a.segment.start_ns+native.modeled_capture_lag_ns <= (
                        p.start_ns-native.max_quote_age_ns)
                    and p.end_ns < a.segment.end_ns+native.modeled_capture_lag_ns]
        if len(matching) != 1:
            return [None]*len(grid)
        snapshots = matching[0].snapshots
        if snapshots is None:
            raise AssertionError("missing snapshots")
        clocks = tuple(q.recv_ns+native.modeled_capture_lag_ns for q in snapshots)
        result: list[int | None] = []
        for ts in grid:
            i = bisect_left(clocks, ts)-1
            q = snapshots[i] if i >= 0 else None
            result.append(q.bid+q.ask if q is not None and ts-q.event_ns <=
                          native.max_quote_age_ns else None)
        return result

    def returns(xs: list[int | None]) -> list[Fraction | None]:
        # Integer ppm return quantization bounds rational complexity and does
        # not amplify near-zero numerical artifacts. Truncation toward zero.
        return [Fraction(int(Fraction((b-a)*1_000_000, a)), 1_000_000)
                if a is not None and b is not None and a else None
                for a, b in zip(xs, xs[1:], strict=False)]

    x, y = returns(prices(nq_symbol)), returns(prices(es_symbol))
    cells: list[LagCell] = []
    for lag in range(-p.max_lag_steps, p.max_lag_steps+1):
        # Positive lag means NQ earlier than ES. Never use this as a live
        # feature: this is an entire-window retrospective diagnostic.
        pairs = [(x[i], y[i+lag]) for i in range(len(x)) if 0 <= i+lag < len(y)]
        known = [(a, b) for a, b in pairs if a is not None and b is not None]
        n = len(known)
        if n < p.min_pairs:
            cells.append(LagCell(lag, len(pairs), n, None, None, None, "INSUFFICIENT"))
            continue
        mx = sum((a for a, _ in known), Fraction())/n
        my = sum((b for _, b in known), Fraction())/n
        xx = sum(((a-mx)**2 for a, _ in known), Fraction())
        yy = sum(((b-my)**2 for _, b in known), Fraction())
        xy = sum(((a-mx)*(b-my) for a, b in known), Fraction())
        if not xx or not yy:
            cells.append(LagCell(lag, len(pairs), n, None, None, None, "DEGENERATE"))
            continue
        agreement = sum(a*b > 0 for a, b in known)*10000//n
        squared = xy*abs(xy)/(xx*yy)
        cells.append(LagCell(lag, len(pairs), n, Rational.of(xy/n), Rational.of(squared),
                             agreement, "DESCRIPTIVE_ONLY"))
    values = (capture.report_sha256, stable_hash((native, p)), nq_symbol, es_symbol, tuple(cells))
    return LagReport(*values, stable_hash(("apex-cross-market-v1", values)))
