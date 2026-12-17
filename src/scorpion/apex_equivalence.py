"""Pre-decision local linear exposure matching, not option replication.

Regresses ETF returns on futures returns using only paired observations
available strictly before the decision. Exact rational arithmetic; no model
promotion and no claim that historical beta persists. Long options only.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_futures import ROOTS, TICK_CENTS, Contract, identifier, integer
from .apex_native import MAX_NS, NS
from .apex_transfer import Rational
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class PairedObservation:
    event_ns: int
    etf_recv_ns: int
    futures_recv_ns: int
    etf_cents: int
    futures_ticks: int

    def __post_init__(self) -> None:
        integer(self.event_ns, 1, MAX_NS)
        integer(self.etf_recv_ns, self.event_ns, MAX_NS)
        integer(self.futures_recv_ns, self.event_ns, MAX_NS)
        integer(self.etf_cents, 1, 100_000_000)
        integer(self.futures_ticks, 1, 10_000_000)


@dataclass(frozen=True, slots=True)
class Exposure:
    signal: str
    underlying: str
    decision_ns: int
    option_contracts: int
    delta_ppm: int
    delta_observed_ns: int
    delta_received_ns: int

    def __post_init__(self) -> None:
        identifier(self.signal)
        if self.underlying not in ROOTS or not self.delta_ppm:
            raise ValueError("directional exposure")
        integer(self.decision_ns, 2, MAX_NS)
        integer(self.option_contracts, 1, 1000)
        integer(self.delta_ppm, -1_000_000, 1_000_000)
        integer(self.delta_observed_ns, 1, self.decision_ns-1)
        integer(self.delta_received_ns, self.delta_observed_ns, self.decision_ns-1)


@dataclass(frozen=True, slots=True)
class MatchPolicy:
    lookback_ns: int
    max_age_ns: int
    max_pair_skew_ns: int
    min_observations: int
    min_r2_bps: int
    max_residual_bps: int
    max_micro_quantity: int

    def __post_init__(self) -> None:
        integer(self.lookback_ns, NS, 86_400_000*NS)
        integer(self.max_age_ns, 1, self.lookback_ns)
        integer(self.max_pair_skew_ns, 0, self.max_age_ns)
        integer(self.min_observations, 4, 64)
        integer(self.min_r2_bps, 0, 10_000)
        integer(self.max_residual_bps, 0, 10_000)
        integer(self.max_micro_quantity, 1, 100)


@dataclass(frozen=True, slots=True)
class Match:
    symbol: str
    state: str
    samples: int
    beta: Rational | None
    r2: Rational | None
    desired_dollar_delta_cents: Rational | None
    selected_quantity: int | None
    residual_bps: Rational | None
    report_sha256: str
    authority: str = "LINEAR_EXPOSURE_RESEARCH_ONLY"
    verifies_option_or_futures_data: bool = False
    authorizes_orders: bool = False


def match_exposure(exposure: Exposure, contract: Contract,
                   observations: tuple[PairedObservation, ...],
                   policy: MatchPolicy) -> Match:
    if contract.root not in ROOTS[exposure.underlying] or not contract.root.startswith("M"):
        raise ValueError("micro matched underlying required")
    if len(observations) > 64 or not (
        contract.start_ms*NS <= exposure.decision_ns < contract.end_ms*NS
    ):
        raise ValueError("dated contract or sample bound")
    # Reject rather than silently drop future samples, duplicates or unsynchronized pairs.
    if any(not max(contract.start_ms*NS, exposure.decision_ns-policy.lookback_ns)
           <= o.event_ns <= min(o.etf_recv_ns, o.futures_recv_ns)
           <= max(o.etf_recv_ns, o.futures_recv_ns) < exposure.decision_ns
           or abs(o.etf_recv_ns-o.futures_recv_ns) > policy.max_pair_skew_ns
           for o in observations):
        raise ValueError("pair timing or availability")
    if any(a.event_ns >= b.event_ns or a.etf_recv_ns >= b.etf_recv_ns
           or a.futures_recv_ns >= b.futures_recv_ns
           for a, b in zip(observations, observations[1:], strict=False)):
        raise ValueError("pair order")

    def finish(state: str, beta: Fraction | None = None, r2: Fraction | None = None,
               desired: Fraction | None = None, qty: int | None = None,
               residual: Fraction | None = None) -> Match:
        a = (contract.symbol, state, len(observations),
             Rational.of(beta) if beta is not None else None,
             Rational.of(r2) if r2 is not None else None,
             Rational.of(desired) if desired is not None else None, qty,
             Rational.of(residual) if residual is not None else None)
        return Match(*a, stable_hash(("apex-exposure-match-v1", exposure, contract,
                                     observations, policy, a)))

    if (len(observations) < policy.min_observations
            or exposure.decision_ns-exposure.delta_observed_ns > policy.max_age_ns
            or exposure.decision_ns-observations[-1].event_ns > policy.max_age_ns):
        return finish("INSUFFICIENT_OR_STALE")
    x = [Fraction(b.futures_ticks-a.futures_ticks, a.futures_ticks)
         for a, b in zip(observations, observations[1:], strict=False)]
    y = [Fraction(b.etf_cents-a.etf_cents, a.etf_cents)
         for a, b in zip(observations, observations[1:], strict=False)]
    mx, my = sum(x, Fraction())/len(x), sum(y, Fraction())/len(y)
    xx = sum(((v-mx)**2 for v in x), Fraction())
    yy = sum(((v-my)**2 for v in y), Fraction())
    xy = sum(((a-mx)*(b-my) for a, b in zip(x, y, strict=True)), Fraction())
    if not xx or not yy:
        return finish("DEGENERATE_RETURNS")
    beta, r2 = xy/xx, xy*xy/(xx*yy)
    if beta <= 0 or r2*10_000 < policy.min_r2_bps:
        return finish("LOCAL_RELATIONSHIP_WEAK", beta, r2)
    last = observations[-1]
    # ETF cents/share × 100 shares × delta × ETF return sensitivity to futures return.
    desired = Fraction(last.etf_cents*100*exposure.option_contracts*exposure.delta_ppm,
                       1_000_000)*beta
    unit = last.futures_ticks*TICK_CENTS[contract.root]
    quantity = min(range(policy.max_micro_quantity+1),
                   key=lambda q: (abs(abs(desired)-q*unit), q))
    residual = abs(abs(desired)-quantity*unit)*10_000/abs(desired)
    if not quantity or residual > policy.max_residual_bps:
        return finish("INTEGER_GRANULARITY_MISMATCH", beta, r2, desired, None, residual)
    return finish("LOCAL_LINEAR_MATCH", beta, r2, desired,
                  quantity if desired > 0 else -quantity, residual)
