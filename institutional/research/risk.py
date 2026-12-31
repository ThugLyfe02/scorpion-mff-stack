"""Local European-option scenario twin: deterministic model, not broker margin."""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from .contracts import finite_number, identifier
from institutional.evidence import digest


def cdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2))


def pdf(x):
    return math.exp(-x*x/2) / math.sqrt(2*math.pi)


def european(spot, strike, years, vol, rate, dividend, right):
    s = finite_number(spot, 1e-8, 1e9)
    k = finite_number(strike, 1e-8, 1e9)
    t = finite_number(years, 0, 30)
    sigma = finite_number(vol, 1e-6, 10)
    r = finite_number(rate, -0.5, 0.5)
    q = finite_number(dividend, -0.5, 0.5)
    if right not in {"CALL", "PUT"}:
        raise ValueError("unsupported option right")
    sign = 1 if right == "CALL" else -1
    if t == 0:
        intrinsic = max(sign * (s-k), 0.0)
        return {"value": intrinsic, "delta": None, "gamma": None, "vega": None}
    st = sigma * math.sqrt(t)
    d1 = (math.log(s/k) + (r-q+sigma*sigma/2)*t) / st
    d2 = d1-st
    es, ek = math.exp(-q*t), math.exp(-r*t)
    value = max(0., sign*(s*es*cdf(sign*d1)-k*ek*cdf(sign*d2)))
    return {"value": value, "delta": sign*es*cdf(sign*d1),
            "gamma": es*pdf(d1)/(s*st), "vega": s*es*pdf(d1)*math.sqrt(t)}


@dataclass(frozen=True)
class Position:
    instrument: str
    underlying: str
    kind: str
    quantity: int
    multiplier: float
    spot: float
    strike: float = 0.0
    years: float = 0.0
    vol: float = 0.2
    rate: float = 0.0
    dividend: float = 0.0
    currency: str = "USD"

    def validate(self):
        identifier(self.instrument)
        identifier(self.underlying)
        if self.currency != "USD" or self.kind not in {"STOCK", "FUTURE", "CALL", "PUT"}:
            raise ValueError("unsupported instrument/currency")
        if type(self.quantity) is not int or not 0 < abs(self.quantity) <= 1_000_000:
            raise ValueError("position quantity")
        finite_number(self.multiplier, 1e-8, 1e6)
        finite_number(self.spot, 1e-8, 1e9)
        if self.kind in {"CALL", "PUT"}:
            european(self.spot, self.strike, self.years, self.vol, self.rate, self.dividend, self.kind)
        elif any((self.strike, self.years, self.rate, self.dividend)):
            raise ValueError("non-option terms")
        return self

    def model(self, spot_shock=0., vol_shift=0., days=0):
        spot = self.spot * (1 + spot_shock)
        if self.kind in {"STOCK", "FUTURE"}:
            return {"value": spot, "delta": 1., "gamma": 0., "vega": 0.}
        return european(spot, self.strike, max(0., self.years-days/365),
                        max(1e-6, self.vol+vol_shift), self.rate, self.dividend, self.kind)


@dataclass(frozen=True)
class Scenario:
    name: str
    spot_shocks: dict[str, float]
    volatility_shift: float
    elapsed_days: int

    def validate(self, underlyings):
        identifier(self.name)
        if set(self.spot_shocks) != underlyings:
            raise ValueError("scenario needs explicit shock for every underlying")
        for shock in self.spot_shocks.values():
            finite_number(shock, -0.99, 5)
        finite_number(self.volatility_shift, -5, 5)
        if type(self.elapsed_days) is not int or not 0 <= self.elapsed_days <= 365:
            raise ValueError("invalid scenario horizon")
        return self


def stress_portfolio(positions, scenarios):
    positions = tuple(p.validate() for p in positions)
    if not 1 <= len(positions) <= 1_000 or len({p.instrument for p in positions}) != len(positions):
        raise ValueError("portfolio bounds or duplicate instrument")
    underlyings = {p.underlying for p in positions}
    scenarios = tuple(s.validate(underlyings) for s in scenarios)
    if not 1 <= len(scenarios) <= 500 or len({s.name for s in scenarios}) != len(scenarios):
        raise ValueError("scenario bounds or duplicate")
    base = {p.instrument: p.model() for p in positions}
    exposures = {}
    for p in positions:
        d = exposures.setdefault(p.underlying, {"delta_dollars": 0., "gamma_dollars": 0., "vega_per_vol_point": 0.,
                                               "undefined_expiry_greeks": 0})
        m = base[p.instrument]
        if m["delta"] is None:
            d["undefined_expiry_greeks"] += 1
            continue
        size = p.quantity*p.multiplier
        d["delta_dollars"] += m["delta"]*p.spot*size
        d["gamma_dollars"] += m["gamma"]*p.spot*p.spot*size
        d["vega_per_vol_point"] += m["vega"]*size*0.01
    results = []
    for s in scenarios:
        legs = []
        for p in positions:
            stressed = p.model(s.spot_shocks[p.underlying], s.volatility_shift, s.elapsed_days)
            pnl = (stressed["value"]-base[p.instrument]["value"])*p.quantity*p.multiplier
            legs.append({"instrument": p.instrument, "pnl_usd": pnl})
        results.append({"scenario": s.name, "pnl_usd": math.fsum(x["pnl_usd"] for x in legs), "legs": legs})
    worst = min(results, key=lambda x: x["pnl_usd"])
    report = {"schema": 1, "model": "European-BSM + linear marks", "authority": "RESEARCH_ONLY",
              "portfolio": digest([asdict(p) for p in positions]), "exposures": exposures, "scenarios": results,
              "worst_scenario": worst["scenario"], "worst_scenario_loss_usd": max(0., -worst["pnl_usd"]),
              "broker_margin_verified": False, "model_limitations": ["no early exercise", "no vol surface/skew", "no exchange margin",
                                                                      "no liquidity/funding gaps or multi-currency"],
              "execution_authority": False}
    report["receipt"] = digest(report)
    return report


def scenario_matrix(underlyings, *, shocks=(-0.20, -0.10, -0.05, 0.05, 0.10, 0.20),
                    vol_shifts=(-0.10, 0.0, 0.15), elapsed_days=(0, 1, 5)):
    """Bounded, deterministic joint and idiosyncratic stress grid.

    The scenario grid is an assumption, not a calibrated market distribution.
    """
    names = sorted(set(underlyings))
    if not 1 <= len(names) <= 16:
        raise ValueError("stress universe bounds")
    scenarios = []
    for shock in shocks:
        for vol in vol_shifts:
            for days in elapsed_days:
                scenarios.append(Scenario(f"joint-{len(scenarios):03}", {n: shock for n in names}, vol, days))
    for name in names:
        for shock in (-0.25, 0.25):
            scenarios.append(Scenario(f"idiosyncratic-{len(scenarios):03}",
                                      {n: shock if n == name else 0. for n in names}, 0.15, 1))
    if len(scenarios) > 500:
        raise ValueError("stress grid budget")
    return tuple(s.validate(set(names)) for s in scenarios)
