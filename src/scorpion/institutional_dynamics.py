"""Passive quantitative hypotheses with explicit model-assumption boundaries.

No fitted institution fingerprint, deterministic causal attribution, latent
inventory estimate, trading instructions, or self-modifying execution.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .institutional_filings import MAX_NS
from .institutional_flow import NS_SECOND, symbol
from .market_intelligence_assets import integer

MAX_DIM = 16


def _finite(x: object, low: float, high: float) -> float:
    if (isinstance(x, bool) or not isinstance(x, (int, float))
            or not math.isfinite(x) or not low <= x <= high):
        raise ValueError("bounded finite model coefficient required")
    return float(x)


class Hawkes:
    """Fixed exponential multivariate model; conservative stability certificate.

    Column-sum bound on integral kernel implies spectral radius < 1.
    Model is hypothetical until parameters are fitted on independent evidence.
    """

    def __init__(self, venues: tuple[str, ...], mu: tuple[float, ...],
                 alpha: tuple[tuple[float, ...], ...],
                 beta: tuple[tuple[float, ...], ...]) -> None:
        d = len(venues)
        if not 1 <= d <= MAX_DIM or len(set(venues)) != d:
            raise ValueError("Hawkes venue roster")
        self.venues = tuple(symbol(v) for v in venues)
        if len(mu) != d or len(alpha) != d or len(beta) != d or any(
            len(row) != d for row in (*alpha, *beta)
        ):
            raise ValueError("Hawkes matrix dimensions")
        self.mu = tuple(_finite(v, 0.000001, 1e6) for v in mu)
        self.alpha = tuple(tuple(_finite(v, 0.0, 1e6) for v in row) for row in alpha)
        self.beta = tuple(tuple(_finite(v, 0.000001, 1e6) for v in row) for row in beta)
        self.column_bound = max(sum(self.alpha[i][j]/self.beta[i][j] for i in range(d))
                                for j in range(d))
        if self.column_bound >= 0.99:
            raise ValueError("Hawkes stability bound violated")
        self.state = [[0.0]*d for _ in range(d)]
        self.event_ns: int | None = None
        self.events = 0

    def _decay(self, event_ns: int) -> None:
        integer(event_ns, 1, MAX_NS)
        if self.event_ns is not None:
            if event_ns < self.event_ns:
                raise ValueError("Hawkes time regression")
            elapsed = (event_ns-self.event_ns)/NS_SECOND
            for i, row in enumerate(self.state):
                for j, value in enumerate(row):
                    row[j] = value*math.exp(-self.beta[i][j]*elapsed)
        self.event_ns = event_ns

    def update(self, venue: str, event_ns: int) -> tuple[float, ...]:
        if venue not in self.venues:
            raise ValueError("Hawkes unknown venue")
        self._decay(event_ns)
        j = self.venues.index(venue)
        for i, row in enumerate(self.state):
            row[j] += self.alpha[i][j]
        self.events += 1
        return self.intensity()

    def intensity(self) -> tuple[float, ...]:
        return tuple(base+sum(row) for base, row in zip(self.mu, self.state, strict=True))

    def report(self, as_of_ns: int) -> dict[str, Any]:
        self._decay(as_of_ns)
        return {"venues": self.venues, "events": self.events,
                "intensity_per_second": self.intensity(),
                "branching_column_sum_upper_bound": self.column_bound,
                "parameter_fit_verified": False, "directional_intent_verified": False}


@dataclass(frozen=True, slots=True)
class GreekScenario:
    """Signed derivatives of assumed dealer inventory, not observed dealer positions.

    Inputs in micro-shares per unit spot change, volatility change or time unit.
    Scenario shocks in micro-units; hedge trade is minus dealer delta change.
    """
    gamma_micro: int
    vanna_micro: int
    charm_micro: int
    spot_shock_micro: int
    vol_shock_micro: int
    time_shock_micro: int

    def evaluate(self) -> dict[str, Any]:
        for value in (self.gamma_micro, self.vanna_micro, self.charm_micro,
                      self.spot_shock_micro, self.vol_shock_micro, self.time_shock_micro):
            integer(value, -10**15, 10**15)
        hedge = -Fraction(self.gamma_micro*self.spot_shock_micro
                          + self.vanna_micro*self.vol_shock_micro
                          + self.charm_micro*self.time_shock_micro, 10**12)
        return {"hypothetical_hedge_shares": {"numerator": hedge.numerator,
                                             "denominator": hedge.denominator},
                "dealer_inventory_observed": False, "forecast_verified": False}


@dataclass(frozen=True, slots=True)
class ShortVolume:
    instrument: str
    trade_date: str
    publication_ns: int
    known_ns: int
    short_volume: int
    short_exempt_volume: int
    total_volume: int

    def report(self, as_of_ns: int) -> dict[str, Any] | None:
        from .institutional_filings import iso_date

        symbol(self.instrument)
        iso_date(self.trade_date)
        integer(self.publication_ns, 1, MAX_NS)
        integer(self.known_ns, self.publication_ns, MAX_NS)
        total = integer(self.total_volume, 1, 10**12)
        short = integer(self.short_volume, 0, total)
        exempt = integer(self.short_exempt_volume, 0, total-short)
        if self.known_ns > as_of_ns:
            return None
        ratio = Fraction(short+exempt, total)
        return {"instrument": self.instrument, "trade_date": self.trade_date,
                "reported_short_plus_exempt_fraction": {"numerator": ratio.numerator,
                                                        "denominator": ratio.denominator},
                "short_interest": None, "accumulation_verified": False}


def regime_alert(values: tuple[int, ...], *, center: int, allowance: int,
                 threshold: int) -> dict[str, Any]:
    """Fixed two-sided CUSUM; not BOCPD and does not refit or change live weights."""
    integer(center, -10**12, 10**12)
    integer(allowance, 0, 10**12)
    integer(threshold, 1, 10**12)
    if len(values) > 100_000:
        raise ValueError("regime observations bound")
    up = down = 0
    alarms = []
    for i, x in enumerate(values):
        integer(x, -10**12, 10**12)
        up = max(0, up+x-center-allowance)
        down = max(0, down+center-x-allowance)
        if up >= threshold or down >= threshold:
            alarms.append(i)
            up = down = 0
    return {"observations": len(values), "alert_indices": alarms,
            "changes_model_weights": False, "parameters_trained": False}
