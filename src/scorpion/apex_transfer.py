"""Exact local option attribution, with explicitly observed endpoints.

Not a pricing model, actual option fill, hedge or causal decomposition.
Greeks are supplied at the initial endpoint; all residual is retained.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_echo import _validate
from .apex_frontier import FrontierReport
from .apex_futures import ROOTS, Plan, identifier, integer
from .provenance import stable_hash

_DAY = 86_400_000
_MAX = 4_102_444_800_000


@dataclass(frozen=True, slots=True)
class Rational:
    numerator: int
    denominator: int

    @classmethod
    def of(cls, value: Fraction) -> Rational:
        return cls(value.numerator, value.denominator)


@dataclass(frozen=True, slots=True)
class OptionObservation:
    signal: str
    underlying: str
    instrument: str
    right: str
    strike_cents: int
    expiry_ms: int
    event_ms: int
    received_ms: int
    spot_cents: int
    premium_cents: int
    iv_bps: int
    delta_ppm: int
    gamma_ppm_per_dollar: int
    vega_cents_per_vol_point: int
    theta_cents_per_day: int

    def __post_init__(self) -> None:
        identifier(self.signal)
        identifier(self.instrument)
        if self.underlying not in ROOTS or self.right not in ("CALL", "PUT"):
            raise ValueError("option scope")
        integer(self.strike_cents, 1, 100_000_000)
        integer(self.expiry_ms, 1, _MAX)
        integer(self.event_ms, 1, self.expiry_ms-1)
        integer(self.received_ms, self.event_ms, self.expiry_ms-1)
        integer(self.spot_cents, 1, 100_000_000)
        integer(self.premium_cents, 0, 100_000_000)
        integer(self.iv_bps, 0, 100_000)
        integer(self.delta_ppm, 0 if self.right == "CALL" else -1_000_000,
                1_000_000 if self.right == "CALL" else 0)
        integer(self.gamma_ppm_per_dollar, 0, 100_000_000)
        integer(self.vega_cents_per_vol_point, 0, 100_000_000)
        integer(self.theta_cents_per_day, -100_000_000, 100_000_000)

    @property
    def identity(self) -> tuple[str, str, str, int, int]:
        return self.underlying, self.instrument, self.right, self.strike_cents, self.expiry_ms


@dataclass(frozen=True, slots=True)
class TransferPolicy:
    max_age_ms: int
    min_direction_share_bps: int
    max_residual_share_bps: int

    def __post_init__(self) -> None:
        integer(self.max_age_ms, 1, 60_000)
        integer(self.min_direction_share_bps, 0, 10_000)
        integer(self.max_residual_share_bps, 0, 10_000)


@dataclass(frozen=True, slots=True)
class Attribution:
    signal: str
    state: str
    delta: Rational | None
    gamma: Rational | None
    vega: Rational | None
    theta: Rational | None
    residual: Rational | None
    observed_change_cents: int | None
    directional_share: Rational | None
    residual_share: Rational | None
    futures_net2: int | None


@dataclass(frozen=True, slots=True)
class TransferReport:
    frontier_sha256: str
    observations_sha256: str
    policy_sha256: str
    rows: tuple[Attribution, ...]
    report_sha256: str
    authority: str = "RESEARCH_ONLY"
    retrospective_only: bool = True
    verifies_option_data: bool = False
    authorizes_orders: bool = False


def analyze_transfer(plan: Plan, frontier: FrontierReport,
                     observations: tuple[OptionObservation, ...],
                     policy: TransferPolicy) -> TransferReport:
    """Long, standard 100-share single option per signal only.

    Premium and spot in cents/share; IV in basis points (100 = one vol
    point). Gamma units are delta per dollar; theta per calendar day.
    All resulting components are exact rational cents per 100-share contract.
    No classification may be used as a pre-entry feature: it uses end data.
    """
    lookup = _validate(plan, frontier)
    signals = {s.identity: s for s in plan.signals}
    grouped: dict[str, list[OptionObservation]] = {}
    if len(observations) > 100_000:
        raise ValueError("option observation bound")
    for item in observations:
        if item.signal not in signals or item.underlying != signals[item.signal].underlying:
            raise ValueError("unbound option observation")
        bucket = grouped.setdefault(item.signal, [])
        if bucket and (item.identity != bucket[-1].identity
                       or item.received_ms <= bucket[-1].received_ms
                       or item.event_ms <= bucket[-1].event_ms):
            raise ValueError("option identity or clock discontinuity")
        bucket.append(item)
    rows: list[Attribution] = []
    for s in plan.signals:
        net = lookup[(s.identity, ROOTS[s.underlying][0], 0, 0, "IMMEDIATE")].net2
        end = s.received_ms+plan.horizon_ms
        items = grouped.get(s.identity, [])
        start_obs = next((x for x in reversed(items) if x.received_ms < s.received_ms), None)
        end_obs = next((x for x in reversed(items) if x.received_ms < end), None)
        if s.kind != "DIRECTIONAL":
            state = "OUT_OF_SCOPE"
        elif (start_obs is None or end_obs is None or end_obs.received_ms <= s.received_ms
              or s.received_ms-start_obs.event_ms > policy.max_age_ms
              or end-end_obs.event_ms > policy.max_age_ms or end >= start_obs.expiry_ms):
            state = "ENDPOINT_UNKNOWN"
        elif (start_obs.delta_ppm*s.side <= 0
              or start_obs.right != ("CALL" if s.side == 1 else "PUT")):
            state = "THESIS_MISMATCH"
        else:
            a, b = start_obs, end_obs
            ds = b.spot_cents-a.spot_cents
            # 100-share multiplier cancels the cents-to-dollars conversion in gamma.
            delta = Fraction(100*a.delta_ppm*ds, 1_000_000)
            gamma = Fraction(a.gamma_ppm_per_dollar*ds*ds, 2_000_000)
            vega = Fraction(100*a.vega_cents_per_vol_point*(b.iv_bps-a.iv_bps), 100)
            theta = Fraction(100*a.theta_cents_per_day*(b.event_ms-a.event_ms), _DAY)
            observed = 100*(b.premium_cents-a.premium_cents)
            residual = Fraction(observed)-delta-gamma-vega-theta
            mass = sum((abs(v) for v in (delta, gamma, vega, theta, residual)), Fraction())
            share = abs(delta)/mass if mass else Fraction()
            unexplained = abs(residual)/mass if mass else Fraction()
            state = ("DIRECTION_DOMINANT" if delta != 0 and observed*delta > 0
                     and share*10_000 >= policy.min_direction_share_bps
                     and unexplained*10_000 <= policy.max_residual_share_bps
                     else "MIXED_OR_UNEXPLAINED")
            # The signed option delta contribution is the candidate directional
            # component, never the actual futures net or an equivalent position.
            rows.append(Attribution(s.identity, state, Rational.of(delta), Rational.of(gamma),
                                    Rational.of(vega), Rational.of(theta), Rational.of(residual),
                                    observed, Rational.of(share), Rational.of(unexplained), net))
            continue
        rows.append(Attribution(s.identity, state, None, None, None, None, None,
                                None, None, None, net))
    material = (frontier.report_sha256, stable_hash(observations), stable_hash(policy), tuple(rows))
    return TransferReport(*material, stable_hash(("apex-transfer-v1", material)))
