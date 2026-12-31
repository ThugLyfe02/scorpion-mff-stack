"""Two-source signed position reconciliation and deterministic scenario economics.

USD only. Options are explicit shocked premium marks, futures cash is assumed
variation-settled at snapshot mark. Margin is a declared envelope, not a broker
margin engine. No live observations or capital authorization.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex
from .institutional_benchmark import SCALE, _json_fraction
from .institutional_filings import MAX_NS
from .institutional_flow import symbol
from .market_intelligence_assets import digest, integer, opaque
from .provenance import canonical_json, stable_hash

INPUT = "scorpion.solvency-twin-input.v1"
BOUND = 10**20


def signing_bytes(role: str, payload: dict[str, Any]) -> bytes:
    if role not in ("BROKER_OBSERVER", "INTERNAL_RECONCILER"):
        raise ValueError("solvency signer role")
    return b"scorpion.solvency-snapshot.v1\0"+role.encode()+b"\0"+canonical_json(payload).encode()


def _snapshot(envelope: dict[str, Any], key: str, role: str,
              policy: dict[str, Any], clock: int) -> dict[str, Any]:
    _fields(envelope, {"payload", "signature"})
    payload: dict[str, Any] = envelope["payload"]
    _fields(payload, {"schema", "authority", "account_pin", "data_class", "observed_ns",
                      "source_sha256", "cash_microusd", "equity_microusd",
                      "working_orders", "positions"})
    if (payload["schema"], payload["authority"], payload["account_pin"], payload["data_class"]) != (
            "scorpion.solvency-snapshot.v1", "RESEARCH_ONLY", policy["account_pin"],
            policy["data_class"]):
        raise ValueError("solvency snapshot scope")
    integer(payload["observed_ns"], max(policy["frozen_ns"], clock-policy["max_snapshot_age_ns"]),
            clock)
    digest(payload["source_sha256"])
    integer(payload["cash_microusd"], -BOUND, BOUND)
    integer(payload["equity_microusd"], -BOUND, BOUND)
    integer(payload["working_orders"], 0, 100_000)
    rows = payload["positions"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
        raise ValueError("solvency position roster")
    by_id = {}
    for row in rows:
        _fields(row, {"instrument", "asset_class", "quantity", "multiplier", "mark_microusd",
                      "maintenance_per_unit_microusd"})
        ident = symbol(row["instrument"])
        asset = row["asset_class"]
        q = integer(row["quantity"], -10**7, 10**7)
        mult = integer(row["multiplier"], 1, 10**6)
        if (not q or ident in by_id or asset not in ("EQUITY", "OPTION", "FUTURE")
                or (asset == "EQUITY" and mult != 1)):
            raise ValueError("solvency position identity or multiplier")
        integer(row["mark_microusd"], 0 if asset == "OPTION" else 1, 10**13)
        integer(row["maintenance_per_unit_microusd"], 0, BOUND)
        by_id[ident] = row
    if list(by_id) != sorted(by_id):
        raise ValueError("solvency canonical position order")
    try:
        Ed25519PublicKey.from_public_bytes(_hex(key, 32)).verify(
            _hex(envelope["signature"], 64), signing_bytes(role, payload))
    except InvalidSignature as exc:
        raise ValueError("solvency snapshot signature") from exc
    return payload


def assess(manifest: dict[str, Any], *, head: str, as_of_ns: int) -> dict[str, Any]:
    _fields(manifest, {"schema", "authority", "policy", "policy_sha256", "broker_snapshot",
                       "ledger_snapshot", "scenarios"})
    if (manifest["schema"], manifest["authority"]) != (INPUT, "RESEARCH_ONLY"):
        raise ValueError("solvency manifest scope")
    digest(head)
    clock = integer(as_of_ns, 1, MAX_NS)
    policy = manifest["policy"]
    _fields(policy, {"schema", "authority", "account_pin", "data_class", "broker_observer_key",
                     "ledger_reconciler_key", "frozen_ns", "max_snapshot_age_ns",
                     "max_snapshot_skew_ns", "scenario_sha256", "max_drawdown_ppm",
                     "minimum_margin_headroom_microusd", "minimum_liquidity_ppm",
                     "minimum_adverse_price_move_ppm"})
    if (policy["schema"], policy["authority"], stable_hash(policy)) != (
            "scorpion.solvency-twin-policy.v1", "RESEARCH_ONLY", digest(manifest["policy_sha256"])):
        raise ValueError("solvency policy pin")
    digest(policy["account_pin"])
    if (policy["data_class"] not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER")
            or _hex(policy["broker_observer_key"], 32) == _hex(policy["ledger_reconciler_key"], 32)):
        raise ValueError("solvency key or data class")
    integer(policy["frozen_ns"], 1, clock)
    integer(policy["max_snapshot_age_ns"], 1, MAX_NS)
    skew = integer(policy["max_snapshot_skew_ns"], 0, policy["max_snapshot_age_ns"])
    max_dd = integer(policy["max_drawdown_ppm"], 0, 10*SCALE)
    buffer = integer(policy["minimum_margin_headroom_microusd"], 0, BOUND)
    min_liq = integer(policy["minimum_liquidity_ppm"], 0, SCALE)
    min_adverse = integer(policy["minimum_adverse_price_move_ppm"], 1, SCALE)
    scenarios = manifest["scenarios"]
    if (stable_hash(scenarios) != digest(policy["scenario_sha256"])
            or not isinstance(scenarios, list) or not 2 <= len(scenarios) <= 32):
        raise ValueError("solvency scenario roster or commitment")
    broker = _snapshot(manifest["broker_snapshot"], policy["broker_observer_key"],
                       "BROKER_OBSERVER", policy, clock)
    ledger = _snapshot(manifest["ledger_snapshot"], policy["ledger_reconciler_key"],
                       "INTERNAL_RECONCILER", policy, clock)
    blockers = []
    if broker["source_sha256"] == ledger["source_sha256"]:
        blockers.append("SHARED_DECLARED_SOURCE")
    if abs(broker["observed_ns"]-ledger["observed_ns"]) > skew:
        blockers.append("SNAPSHOT_SKEW")
    if any(broker[f] != ledger[f] for f in ("cash_microusd", "equity_microusd", "positions",
                                            "working_orders")):
        blockers.append("RECONCILIATION_MISMATCH")
    if broker["working_orders"] or ledger["working_orders"]:
        blockers.append("WORKING_ORDERS_UNMODELED")
    book = {r["instrument"]: r for r in broker["positions"]}
    cash = broker["cash_microusd"]
    initial = cash+sum(r["quantity"]*r["multiplier"]*r["mark_microusd"]
                       for r in book.values() if r["asset_class"] != "FUTURE")
    if initial != broker["equity_microusd"] or initial <= 0 or initial > BOUND:
        blockers.append("INITIAL_EQUITY_RECONCILIATION")
    # Refuse to produce attractive scenario metrics on an unreconciled base.
    if blockers:
        return _report(manifest, head, clock, blockers, [], None, None, False)
    initial_margin = sum(abs(r["quantity"])*r["maintenance_per_unit_microusd"]
                         for r in book.values())
    if initial-initial_margin < buffer:
        blockers.append("INITIAL_MARGIN_HEADROOM")
    paths = []
    seen: set[str] = set()
    vectors: set[str] = set()
    adverse: set[str] = set()
    worst_headroom = Fraction(initial-initial_margin)
    worst_dd = Fraction()
    joint_adverse = False
    for scenario in scenarios:
        _fields(scenario, {"scenario", "steps"})
        ident = opaque(scenario["scenario"])
        steps = scenario["steps"]
        if ident in seen or not isinstance(steps, list) or not 1 <= len(steps) <= 24:
            raise ValueError("solvency scenario identity or path")
        seen.add(ident)
        vp = stable_hash(steps)
        if vp in vectors:
            blockers.append("DUPLICATE_SCENARIO_PATH")
        vectors.add(vp)
        elapsed = 0
        prior_financing = 0
        peak = Fraction(initial)
        path = []
        for step in steps:
            _fields(step, {"elapsed_ns", "cumulative_financing_microusd", "marks"})
            elapsed = integer(step["elapsed_ns"], elapsed+1, MAX_NS)
            financing = integer(step["cumulative_financing_microusd"], prior_financing, BOUND)
            prior_financing = financing
            marks = step["marks"]
            if not isinstance(marks, list) or len(marks) != len(book):
                raise ValueError("solvency complete scenario vector required")
            visited: set[str] = set()
            stressed = Fraction(cash-financing)
            margin = Fraction()
            friction = Fraction()
            coverages: list[Fraction] = []
            step_adverse: set[str] = set()
            for mark in marks:
                _fields(mark, {"instrument", "mark_microusd", "maintenance_per_unit_microusd",
                               "liquidatable_quantity", "liquidation_cost_per_unit_microusd",
                               "residual_haircut_per_unit_microusd"})
                instrument = symbol(mark["instrument"])
                if instrument in visited or instrument not in book:
                    raise ValueError("solvency duplicate or unknown instrument")
                visited.add(instrument)
                pos = book[instrument]
                q, mult, p0 = pos["quantity"], pos["multiplier"], pos["mark_microusd"]
                p = integer(mark["mark_microusd"], 0 if pos["asset_class"] == "OPTION" else 1,
                            10**13)
                m = integer(mark["maintenance_per_unit_microusd"], 0, BOUND)
                available = integer(mark["liquidatable_quantity"], 0, abs(q))
                cost = integer(mark["liquidation_cost_per_unit_microusd"], 0, BOUND)
                haircut = integer(mark["residual_haircut_per_unit_microusd"], cost, BOUND)
                margin += abs(q)*m
                friction += available*cost+(abs(q)-available)*haircut
                coverages.append(Fraction(available*SCALE, abs(q)))
                stressed += q*mult*(p-p0 if pos["asset_class"] == "FUTURE" else p)
                if q*(p-p0) < 0 and abs(p-p0)*SCALE >= max(1, p0)*min_adverse:
                    adverse.add(instrument)
                    step_adverse.add(instrument)
            if list(r["instrument"] for r in marks) != sorted(book):
                raise ValueError("solvency canonical shock order")
            joint_adverse |= len(step_adverse) == len(book)
            peak = max(peak, stressed)
            dd = (peak-stressed)*SCALE/peak
            liquidation = stressed-friction
            headroom = liquidation-margin
            worst_headroom = min(worst_headroom, headroom)
            worst_dd = max(worst_dd, dd)
            coverage = min(coverages)
            flags = []
            if stressed <= 0 or liquidation <= 0:
                flags.append("STRESSED_EQUITY_NONPOSITIVE")
            if headroom < buffer:
                flags.append("STRESSED_MARGIN_HEADROOM")
            if dd > max_dd or (initial-liquidation)*SCALE/initial > max_dd:
                flags.append("STRESSED_DRAWDOWN")
            if coverage < min_liq:
                flags.append("STRESSED_UNIT_LIQUIDITY")
            blockers.extend(flags)
            path.append({"elapsed_ns": elapsed, "equity_microusd": _json_fraction(stressed),
                         "liquidation_equity_microusd": _json_fraction(liquidation),
                         "declared_margin_microusd": _json_fraction(margin),
                         "margin_headroom_microusd": _json_fraction(headroom),
                         "minimum_position_unit_liquidity_ppm": _json_fraction(coverage),
                         "mark_drawdown_ppm": _json_fraction(dd), "flags": flags})
        paths.append({"scenario": ident, "path": path})
    if set(book) != adverse or not joint_adverse:
        blockers.append("INSUFFICIENT_ADVERSE_SCENARIO_COVERAGE")
    return _report(manifest, head, clock, blockers, paths, worst_headroom, worst_dd, True)


def _report(manifest: dict[str, Any], head: str, clock: int, blockers: list[str],
            paths: list[dict[str, Any]], headroom: Fraction | None, dd: Fraction | None,
            reconciled: bool) -> dict[str, Any]:
    output = {"schema": "scorpion.solvency-twin-report.v1", "authority": "RESEARCH_ONLY",
              "journal_head": head, "as_of_ns": clock, "input_sha256": stable_hash(manifest),
              "data_class": manifest["policy"]["data_class"], "reconciled_declared_snapshots":
              reconciled, "scenarios": paths,
              "worst_margin_headroom_microusd": _json_fraction(headroom),
              "worst_mark_drawdown_ppm": _json_fraction(dd), "flags": sorted(set(blockers)),
              "status": "SOLVENCY_REVIEW_REQUIRED" if blockers else "DECLARED_SCENARIO_LIMITS_MET",
              "broker_authenticity_verified": False, "actual_margin_verified": False,
              "derivative_price_model_verified": False, "authorizes_orders": False,
              "certifies_capital_preservation": False}
    return {**output, "report_sha256": stable_hash(output)}


COMPARE_INPUT = "scorpion.solvency-counterfactual-input.v1"


def compare(manifest: dict[str, Any], *, head: str, as_of_ns: int) -> dict[str, Any]:
    """Paired hypothetical static reductions, never an order or recommendation.

    Both paths use the exact same baseline scenario marks and financing; the
    alternative pays explicit hypothetical unwind fees at the initial marks.
    This is intentionally not an optimized or dynamic liquidation strategy.
    """
    _fields(manifest, {"schema", "authority", "baseline", "alternatives"})
    if (manifest["schema"], manifest["authority"]) != (COMPARE_INPUT, "RESEARCH_ONLY"):
        raise ValueError("counterfactual scope")
    baseline = manifest["baseline"]
    base_report = assess(baseline, head=head, as_of_ns=as_of_ns)
    alternatives = manifest["alternatives"]
    if not isinstance(alternatives, list) or not 1 <= len(alternatives) <= 16:
        raise ValueError("counterfactual alternative roster")
    outputs = []
    if base_report["reconciled_declared_snapshots"]:
        signed = baseline["broker_snapshot"]["payload"]
        book = {r["instrument"]: r for r in signed["positions"]}
        seen: set[str] = set()
        for alternative in alternatives:
            _fields(alternative, {"alternative", "reductions"})
            ident = opaque(alternative["alternative"])
            reductions = alternative["reductions"]
            if ident in seen or not isinstance(reductions, list) or len(reductions) != len(book):
                raise ValueError("counterfactual unique complete alternative")
            seen.add(ident)
            proposed: dict[str, int] = {}
            cash = signed["cash_microusd"]
            initial_friction = 0
            for row in reductions:
                _fields(row, {"instrument", "remaining_quantity",
                              "unwind_cost_per_unit_microusd"})
                name = symbol(row["instrument"])
                if name in proposed or name not in book:
                    raise ValueError("counterfactual foreign or duplicate instrument")
                position = book[name]
                q = position["quantity"]
                retained = integer(row["remaining_quantity"], min(q, 0), max(q, 0))
                cost = integer(row["unwind_cost_per_unit_microusd"], 0, BOUND)
                initial_friction += abs(q-retained)*cost
                if position["asset_class"] != "FUTURE":
                    cash += (q-retained)*position["multiplier"]*position["mark_microusd"]
                proposed[name] = retained
            if list(proposed) != sorted(book):
                raise ValueError("counterfactual canonical reduction order")
            if all(q == book[n]["quantity"] for n, q in proposed.items()):
                raise ValueError("counterfactual unchanged portfolio")
            cash -= initial_friction
            paths = []
            worst = None
            for scenario, baseline_path in zip(baseline["scenarios"], base_report["scenarios"],
                                               strict=True):
                steps = []
                for step, reference in zip(scenario["steps"], baseline_path["path"], strict=True):
                    equity = Fraction(cash-step["cumulative_financing_microusd"])
                    margin = Fraction()
                    friction = Fraction()
                    for shock in step["marks"]:
                        name = shock["instrument"]
                        position = book[name]
                        retained = proposed[name]
                        p = shock["mark_microusd"]
                        base_mark = position["mark_microusd"]
                        equity += retained*position["multiplier"]*(
                            p-base_mark if position["asset_class"] == "FUTURE" else p)
                        margin += abs(retained)*shock["maintenance_per_unit_microusd"]
                        available = min(abs(retained), shock["liquidatable_quantity"])
                        friction += available*shock["liquidation_cost_per_unit_microusd"]
                        friction += (abs(retained)-available)*shock[
                            "residual_haircut_per_unit_microusd"]
                    adjusted = equity-friction
                    headroom = adjusted-margin
                    ref_value = Fraction(**reference["margin_headroom_microusd"])
                    improvement = headroom-ref_value
                    worst = improvement if worst is None else min(worst, improvement)
                    steps.append({"elapsed_ns": step["elapsed_ns"],
                                  "hypothetical_equity_microusd": _json_fraction(equity),
                                  "hypothetical_liquidation_equity_microusd":
                                  _json_fraction(adjusted),
                                  "hypothetical_margin_headroom_microusd": _json_fraction(headroom),
                                  "paired_headroom_delta_microusd": _json_fraction(improvement)})
                paths.append({"scenario": scenario["scenario"], "path": steps})
            outputs.append({"alternative": ident, "initial_declared_unwind_cost_microusd":
                            initial_friction, "paths": paths,
                            "worst_paired_headroom_delta_microusd": _json_fraction(worst)})
    report = {"schema": "scorpion.solvency-counterfactual-report.v1", "authority": "RESEARCH_ONLY",
              "journal_head": head, "as_of_ns": as_of_ns, "input_sha256": stable_hash(manifest),
              "baseline_report_sha256": base_report["report_sha256"],
              "data_class": base_report["data_class"], "baseline_flags": base_report["flags"],
              "alternatives": outputs, "alternative_source": "HYPOTHETICAL_STATIC_REDUCTION",
              "status": "PAIRED_DIAGNOSTICS_ONLY" if outputs else "BASE_RECONCILIATION_REQUIRED",
              "actual_unwind_execution_verified": False, "ranking_authorizes_orders": False,
              "authorizes_orders": False, "certifies_capital_preservation": False}
    return {**report, "report_sha256": stable_hash(report)}
