"""Deterministic joint spot/volatility/time and declared margin stress generation.

European Black-Scholes sensitivity is mark-anchored and explicitly hypothetical;
not an exchange margin calculator or reliable American option valuation.
"""
from __future__ import annotations

import math
from typing import Any

from .execution_meta_labels import _fields
from .institutional_filings import MAX_NS
from .institutional_flow import symbol
from .market_intelligence_assets import digest, integer, opaque
from .provenance import stable_hash

INPUT = "scorpion.adversarial-portfolio-scenarios-input.v1"
SCALE = 1_000_000
YEAR_NS = 365*24*3600*10**9


def premium(spot: float, strike: float, sigma: float, years: float, rate: float, call: bool) -> float:
    if years <= 0:
        return max(0., spot-strike if call else strike-spot)
    d1 = (math.log(spot/strike)+(rate+sigma*sigma/2)*years)/(sigma*math.sqrt(years))
    d2 = d1-sigma*math.sqrt(years)

    def cdf(x: float) -> float:
        return math.erfc(-x/math.sqrt(2))/2

    discounted = strike*math.exp(-rate*years)
    return max(0., spot*cdf(d1)-discounted*cdf(d2) if call
               else discounted*cdf(-d2)-spot*cdf(-d1))


def generate(manifest: dict[str, Any], *, as_of_ns: int) -> dict[str, Any]:
    _fields(manifest, {"schema", "authority", "plan", "plan_pin"})
    plan = manifest["plan"]
    if (manifest["schema"], manifest["authority"], stable_hash(plan)) != (
            INPUT, "RESEARCH_ONLY", digest(manifest["plan_pin"])):
        raise ValueError("scenario generation commitment")
    _fields(plan, {"frozen_ns", "positions", "underlyings", "paths"})
    integer(plan["frozen_ns"], 1, as_of_ns)
    positions = plan["positions"]
    underlyings = plan["underlyings"]
    paths = plan["paths"]
    if (not isinstance(positions, list) or not 1 <= len(positions) <= 64
            or not isinstance(underlyings, dict) or not 1 <= len(underlyings) <= 64
            or not isinstance(paths, list) or not 2 <= len(paths) <= 32):
        raise ValueError("scenario roster bounds")
    for sym, spot in underlyings.items():
        symbol(sym)
        integer(spot, 1, 10**13)
    by_id = {}
    for p in positions:
        _fields(p, {"instrument", "underlying", "asset_class", "quantity", "multiplier",
                    "mark_microusd", "maintenance_per_unit_microusd", "option"})
        ident = symbol(p["instrument"])
        if ident in by_id or p["underlying"] not in underlyings:
            raise ValueError("scenario position mapping")
        asset = p["asset_class"]
        if asset not in ("EQUITY", "FUTURE", "OPTION"):
            raise ValueError("scenario asset")
        if not integer(p["quantity"], -10**7, 10**7):
            raise ValueError("scenario zero quantity")
        integer(p["multiplier"], 1, 1 if asset == "EQUITY" else 10**6)
        integer(p["mark_microusd"], 0 if asset == "OPTION" else 1, 10**13)
        integer(p["maintenance_per_unit_microusd"], 0, 10**20)
        opt = p["option"]
        if asset == "OPTION":
            _fields(opt, {"right", "strike_microusd", "iv_ppm", "rate_ppm", "expiry_ns"})
            if opt["right"] not in ("CALL", "PUT"):
                raise ValueError("scenario option right")
            integer(opt["strike_microusd"], 1, 10**13)
            integer(opt["iv_ppm"], 1_000, 5*SCALE)
            integer(opt["rate_ppm"], -SCALE, SCALE)
            integer(opt["expiry_ns"], plan["frozen_ns"]+1,
                    min(MAX_NS, plan["frozen_ns"]+10*YEAR_NS))
        elif opt is not None:
            raise ValueError("non-option parameters")
        by_id[ident] = p
    if set(underlyings) != {p["underlying"] for p in positions}:
        raise ValueError("unused scenario underlying")
    scenarios = []
    seen = set()
    vectors = set()
    for path in paths:
        _fields(path, {"scenario", "steps"})
        ident = opaque(path["scenario"])
        if ident in seen or not isinstance(path["steps"], list) or not 1 <= len(path["steps"]) <= 24:
            raise ValueError("scenario path identity or bound")
        seen.add(ident)
        elapsed = financing = 0
        steps = []
        for step in path["steps"]:
            _fields(step, {"elapsed_ns", "spot_shocks_ppm", "vol_shocks_ppm", "margin_multiple_ppm",
                           "liquidity_ppm", "liquidation_cost_ppm", "residual_cost_ppm",
                           "cumulative_financing_microusd"})
            elapsed = integer(step["elapsed_ns"], elapsed+1, min(YEAR_NS, MAX_NS-plan["frozen_ns"]))
            financing = integer(step["cumulative_financing_microusd"], financing, 10**20)
            margin = integer(step["margin_multiple_ppm"], SCALE, 10*SCALE)
            liq = integer(step["liquidity_ppm"], 0, SCALE)
            cost = integer(step["liquidation_cost_ppm"], 0, SCALE)
            residual = integer(step["residual_cost_ppm"], cost, 10*SCALE)
            if (set(step["spot_shocks_ppm"]) != set(underlyings)
                    or set(step["vol_shocks_ppm"]) != set(underlyings)):
                raise ValueError("scenario complete joint shock required")
            marks = []
            for sym, p in sorted(by_id.items()):
                under = p["underlying"]
                shock = integer(step["spot_shocks_ppm"][under], -999_999, 5*SCALE)
                vol = integer(step["vol_shocks_ppm"][under], -5*SCALE, 5*SCALE)
                p0 = p["mark_microusd"]
                if p["asset_class"] == "OPTION":
                    o = p["option"]
                    t = (o["expiry_ns"]-plan["frozen_ns"])/YEAR_NS
                    iv = o["iv_ppm"]
                    stressed_iv = integer(iv+vol, 1_000, 10*SCALE)
                    spot = underlyings[under]
                    args = (o["strike_microusd"], o["rate_ppm"]/SCALE, o["right"] == "CALL")
                    start = premium(spot, args[0], iv/SCALE, t, args[1], args[2])
                    remaining = t-elapsed/YEAR_NS
                    end = premium(spot*(SCALE+shock)/SCALE, args[0], stressed_iv/SCALE,
                                  remaining, args[1], args[2])
                    expired = elapsed >= o["expiry_ns"]-plan["frozen_ns"]
                    mark = max(0, round(end if expired else p0+end-start))
                else:
                    mark = max(1, p0*(SCALE+shock)//SCALE)
                integer(mark, 0, 10**13)
                notional = max(mark, p0)*p["multiplier"]
                maintenance = integer((p["maintenance_per_unit_microusd"]*margin+SCALE-1)//SCALE,
                                      0, 10**20)
                marks.append({"instrument": sym, "mark_microusd": mark,
                              "maintenance_per_unit_microusd": maintenance,
                              "liquidatable_quantity": abs(p["quantity"])*liq//SCALE,
                              "liquidation_cost_per_unit_microusd": (notional*cost+SCALE-1)//SCALE,
                              "residual_haircut_per_unit_microusd": (
                                  notional*residual+SCALE-1)//SCALE})
            steps.append({"elapsed_ns": elapsed, "cumulative_financing_microusd": financing,
                          "marks": marks})
        vector = stable_hash(steps)
        if vector in vectors:
            raise ValueError("scenario duplicate generated vector")
        vectors.add(vector)
        scenarios.append({"scenario": ident, "steps": steps})
    result = {"schema": "scorpion.adversarial-portfolio-scenarios.v1", "authority": "RESEARCH_ONLY",
              "plan_sha256": manifest["plan_pin"], "as_of_ns": as_of_ns,
              "position_roster_sha256": stable_hash(positions), "scenarios": scenarios,
              "scenario_sha256": stable_hash(scenarios), "pricing_model": "EUROPEAN_MARK_ANCHORED",
              "broker_margin_verified": False, "actual_liquidity_verified": False,
              "authorizes_orders": False, "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}
