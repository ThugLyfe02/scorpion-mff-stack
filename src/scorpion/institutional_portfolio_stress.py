"""Static-position, multi-scenario portfolio stress laboratory.

Hypothetical linear equity exposures in one currency; not an account snapshot,
historical replay, derivative pricer, liquidation strategy, VaR or risk approval.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any

from .execution_meta_labels import _fields
from .institutional_benchmark import SCALE, _json_fraction
from .institutional_filings import MAX_NS
from .institutional_flow import symbol
from .market_intelligence_assets import digest, integer, opaque
from .provenance import stable_hash

INPUT = "scorpion.portfolio-economic-simulator-input.v1"
BOUND = 10**18


def simulate(manifest: dict[str, Any], *, head: str, as_of_ns: int) -> dict[str, Any]:
    _fields(manifest, {"schema", "authority", "cash_microusd", "positions", "scenarios",
                       "max_drawdown_ppm", "max_gross_exposure_ppm",
                       "max_concentration_ppm", "minimum_liquidation_coverage_ppm"})
    if (manifest["schema"], manifest["authority"]) != (INPUT, "RESEARCH_ONLY"):
        raise ValueError("portfolio simulator scope")
    digest(head)
    integer(as_of_ns, 1, MAX_NS)
    cash = integer(manifest["cash_microusd"], -BOUND, BOUND)
    max_dd = integer(manifest["max_drawdown_ppm"], 0, 10*SCALE)
    max_gross = integer(manifest["max_gross_exposure_ppm"], 0, 100*SCALE)
    max_conc = integer(manifest["max_concentration_ppm"], 0, SCALE)
    min_coverage = integer(manifest["minimum_liquidation_coverage_ppm"], 0, SCALE)
    positions = manifest["positions"]
    if not isinstance(positions, list) or not 1 <= len(positions) <= 64:
        raise ValueError("portfolio position roster")
    book: dict[str, tuple[int, int]] = {}
    for row in positions:
        _fields(row, {"instrument", "quantity", "initial_price_microusd"})
        ident = symbol(row["instrument"])
        qty = integer(row["quantity"], -10**9, 10**9)
        price = integer(row["initial_price_microusd"], 1, 10**12)
        if not qty or ident in book:
            raise ValueError("portfolio duplicate or zero position")
        book[ident] = (qty, price)
    initial = cash+sum(q*p for q, p in book.values())
    if initial <= 0 or initial > BOUND:
        raise ValueError("portfolio positive initial equity required")
    initial_gross = sum(abs(q)*p for q, p in book.values())
    flags: set[str] = set()
    if Fraction(initial_gross*SCALE, initial) > max_gross:
        flags.add("INITIAL_GROSS_EXPOSURE_BREACH")
    if Fraction(max(abs(q)*p for q, p in book.values())*SCALE, initial_gross) > max_conc:
        flags.add("INITIAL_CONCENTRATION_BREACH")
    scenarios = manifest["scenarios"]
    if not isinstance(scenarios, list) or not 2 <= len(scenarios) <= 32:
        raise ValueError("portfolio scenario bounds")
    seen: set[str] = set()
    reports = []
    worst_dd = Fraction()
    worst_liq = Fraction(initial)
    for scenario in scenarios:
        _fields(scenario, {"scenario", "steps"})
        name = opaque(scenario["scenario"])
        steps = scenario["steps"]
        if name in seen or not isinstance(steps, list) or not 1 <= len(steps) <= 24:
            raise ValueError("portfolio scenario identity or step bounds")
        seen.add(name)
        peak = Fraction(initial)
        prior_time = 0
        path = []
        scenario_flags: set[str] = set()
        for step in steps:
            _fields(step, {"elapsed_ns", "shocks"})
            prior_time = integer(step["elapsed_ns"], prior_time+1, MAX_NS)
            shocks = step["shocks"]
            if not isinstance(shocks, list) or len(shocks) != len(book):
                raise ValueError("portfolio incomplete scenario shock vector")
            marks: dict[str, Fraction] = {}
            friction = gross = covered = Fraction()
            for shock in shocks:
                _fields(shock, {"instrument", "return_from_initial_ppm", "liquidatable_quantity",
                                "liquidation_cost_ppm", "residual_haircut_ppm"})
                instrument = symbol(shock["instrument"])
                if instrument not in book or instrument in marks:
                    raise ValueError("portfolio foreign or duplicate shock instrument")
                q, p = book[instrument]
                r = integer(shock["return_from_initial_ppm"], -SCALE+1, 10*SCALE)
                available = integer(shock["liquidatable_quantity"], 0, abs(q))
                cost = integer(shock["liquidation_cost_ppm"], 0, SCALE)
                haircut = integer(shock["residual_haircut_ppm"], cost, 10*SCALE)
                stressed_price = Fraction(p*(SCALE+r), SCALE)
                marks[instrument] = q*stressed_price
                gross += abs(q)*stressed_price
                covered += available*stressed_price
                # Both long and short liquidation costs reduce equity.
                friction += stressed_price*(available*cost+(abs(q)-available)*haircut)/SCALE
            marked = cash+sum(marks.values(), Fraction())
            liquidation = marked-friction
            peak = max(peak, marked)
            dd = (peak-marked)*SCALE/peak
            coverage = covered*SCALE/gross
            concentration = max(abs(v) for v in marks.values())*SCALE/gross
            leverage = gross*SCALE/marked if marked > 0 else None
            step_flags = []
            if marked <= 0 or liquidation <= 0:
                step_flags.append("NONPOSITIVE_STRESSED_EQUITY")
            if dd > max_dd:
                step_flags.append("MARK_DRAWDOWN_BREACH")
            if (initial-liquidation)*SCALE/initial > max_dd:
                step_flags.append("LIQUIDATION_LOSS_BREACH")
            if leverage is None or leverage > max_gross:
                step_flags.append("GROSS_EXPOSURE_BREACH")
            if concentration > max_conc:
                step_flags.append("CONCENTRATION_BREACH")
            if coverage < min_coverage:
                step_flags.append("LIQUIDITY_COVERAGE_BREACH")
            worst_dd = max(worst_dd, dd)
            worst_liq = min(worst_liq, liquidation)
            scenario_flags.update(step_flags)
            path.append({"elapsed_ns": prior_time, "marked_equity_microusd": _json_fraction(marked),
                         "liquidation_adjusted_equity_microusd": _json_fraction(liquidation),
                         "liquidation_friction_microusd": _json_fraction(friction),
                         "gross_notional_microusd": _json_fraction(gross),
                         "net_notional_microusd": _json_fraction(sum(marks.values(), Fraction())),
                         "drawdown_ppm": _json_fraction(dd),
                         "gross_exposure_ppm": _json_fraction(leverage),
                         "concentration_ppm": _json_fraction(concentration),
                         "liquidation_coverage_ppm": _json_fraction(coverage),
                         "flags": sorted(step_flags)})
        flags.update(scenario_flags)
        reports.append({"scenario": name, "path": path, "flags": sorted(scenario_flags)})
    output = {"schema": "scorpion.portfolio-economic-simulator-report.v1",
              "authority": "RESEARCH_ONLY", "data_class": "HYPOTHETICAL_SCENARIO",
              "journal_head": head, "as_of_ns": as_of_ns, "input_sha256": stable_hash(manifest),
              "initial_equity_microusd": initial,
              "initial_gross_notional_microusd": initial_gross,
              "worst_mark_drawdown_ppm": _json_fraction(worst_dd),
              "worst_liquidation_adjusted_equity_microusd": _json_fraction(worst_liq),
              "scenarios": reports, "flags": sorted(flags),
              "status": "STRESS_REVIEW_REQUIRED" if flags else "DECLARED_STRESS_LIMITS_MET",
              "broker_positions_verified": False, "dynamic_liquidation_modeled": False,
              "probabilistic_risk_verified": False, "authorizes_orders": False,
              "certifies_capital_preservation": False}
    return {**output, "report_sha256": stable_hash(output)}
