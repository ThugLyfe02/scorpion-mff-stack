"""Frozen execution-cost stress cohorts and independently signed replay checks.

Costs are normalized per case, not cash P&L, capital-at-risk or portfolio
drawdown. No execution authority; no hindsight replacement of missing evidence.
"""
from __future__ import annotations

from fractions import Fraction
from typing import TYPE_CHECKING, Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import institutional_execution_memory as memory
from . import institutional_execution_regret as regret
from .execution_meta_labels import _fields, _hex
from .institutional_benchmark import SCALE, _json_fraction
from .institutional_filings import MAX_NS
from .institutional_twin_calibration import CaptureSource, _verify
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

POLICY = "scorpion.capital-qualification-policy.v1"
RESULT = "scorpion.capital-qualification-result.v1"
REPLAY_PREVIEW = "scorpion.capital-replay-preview-input.v1"
REPLAY_FINALIZE = "scorpion.capital-replay-finalize-input.v1"
REPLAY = "scorpion.capital-replay-witness.v1"
FINALIZE = "scorpion.capital-qualification-finalize-input.v1"
MAX_CAMPAIGNS = 8


def signing_bytes(receipt: dict[str, Any]) -> bytes:
    return b"scorpion.capital-replay-witness.v1\0"+canonical_json(receipt).encode()


def _scope(entry: dict[str, Any]) -> tuple[str, str, str]:
    return (entry["model_revision_sha256"], entry["account_pin"],
            entry["plan"]["payload"]["data_class"])


def register(policy: dict[str, Any], registry: Registry) -> tuple[int, tuple[str, ...]]:
    _fields(policy, {"schema", "authority", "model_revision_sha256", "account_pin", "data_class",
                     "frozen_ns", "cutoff_ns", "regret_plan_pins", "witness_key",
                     "fee_multiplier_ppm", "filled_impact_ppm", "unfilled_shock_ppm",
                     "tail_mass_ppm", "max_tail_cost_ppm", "max_single_cost_ppm",
                     "max_cohort_mean_ppm", "minimum_fill_ppm"})
    if (policy["schema"], policy["authority"]) != (POLICY, "RESEARCH_ONLY"):
        raise ValueError("capital policy scope")
    scope = (digest(policy["model_revision_sha256"]), digest(policy["account_pin"]),
             policy["data_class"])
    if scope[2] not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("capital data class")
    freeze = integer(policy["frozen_ns"], 1, MAX_NS)
    cutoff = integer(policy["cutoff_ns"], freeze+1, MAX_NS)
    witness = _hex(policy["witness_key"], 32)
    integer(policy["fee_multiplier_ppm"], SCALE, 10*SCALE)
    integer(policy["tail_mass_ppm"], 1, SCALE)
    integer(policy["minimum_fill_ppm"], 1, SCALE)
    for field in ("filled_impact_ppm", "unfilled_shock_ppm", "max_tail_cost_ppm",
                  "max_single_cost_ppm", "max_cohort_mean_ppm"):
        integer(policy[field], 0, 10**9)
    pins = policy["regret_plan_pins"]
    if not isinstance(pins, list) or not 1 <= len(pins) <= MAX_CAMPAIGNS:
        raise ValueError("capital campaign roster")
    if pins != sorted(set(digest(pin) for pin in pins)):
        raise ValueError("capital campaign pin order")
    # All unobserved, unused registered parents in this scope must be represented.
    # Including only successful cohorts after their outcomes is prohibited.
    eligible = {p for p, entry in registry.execution_plans.items()
                if _scope(entry) == scope and p not in registry.execution_entries
                and p not in registry.capital_parent_pins}
    seen = set()
    for pin in pins:
        plan = registry.regret_plans.get(pin)
        if plan is None or pin in registry.regret_results:
            raise ValueError("capital regret plan missing or already observed")
        parent_pin = plan["memory_plan_sha256"]
        if parent_pin not in eligible or parent_pin in seen:
            raise ValueError("capital parent not eligible or already reserved")
        parent = registry.execution_plans[parent_pin]
        _, cases = memory.validate_plan(parent)
        if (freeze < plan["frozen_ns"] or freeze >= min(c.decision_ns for c in cases.values())
                or cutoff <= max(c.decision_ns+c.delay_ns+c.wait_ns for c in cases.values())):
            raise ValueError("capital freeze or horizon")
        if witness in {_hex(parent[k], 32) for k in
                       ("supervisor_key", "observer_key", "archive_reviewer_key")} | {
                           _hex(plan["reviewer_key"], 32)}:
            raise ValueError("capital witness key conflict")
        seen.add(parent_pin)
    if seen != eligible:
        raise ValueError("capital scope roster omits registered parent")
    return freeze, tuple(sorted(seen))


def _replay_context(policy: dict[str, Any], pin: str, registry: Registry) -> tuple[
        dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    if pin not in policy["regret_plan_pins"]:
        raise ValueError("capital replay foreign campaign")
    plan = registry.regret_plans[pin]
    parent_pin = plan["memory_plan_sha256"]
    entry = registry.regret_entries.get(pin)
    if entry is None:
        raise ValueError("capital replay requires archived regret evidence")
    return plan, registry.execution_plans[parent_pin], registry.execution_entries[parent_pin], entry


def receipt(policy: dict[str, Any], pin: str, registry: Registry, *,
            reviewed_ns: int) -> dict[str, Any]:
    _, _, parent_entry, entry = _replay_context(policy, pin, registry)
    report = entry["report"]
    integer(reviewed_ns, entry["review"]["reviewed_ns"], policy["cutoff_ns"])
    # Compact, stable capture commitment; raw market data stay in private source journal.
    captures = sorted({(r["capture_head"], r["capture_report_sha256"]) for r in report["evidence"]})
    return {"schema": "scorpion.capital-replay-receipt.v1", "authority": "RESEARCH_ONLY",
            "policy_sha256": stable_hash(policy), "regret_plan_sha256": pin,
            "regret_report_sha256": report["report_sha256"],
            "parent_report_sha256": parent_entry["report"]["report_sha256"],
            "capture_commitment_sha256": stable_hash(captures),
            "reviewed_ns": reviewed_ns, "decision": "MATCHED_REPLAY_REVIEW_ONLY"}


def replay(policy: dict[str, Any], pin: str, registry: Registry,
           captures: dict[str, CaptureSource], *, reviewed_ns: int) -> dict[str, Any]:
    plan, parent, parent_entry, entry = _replay_context(policy, pin, registry)
    for source in captures.values():
        if _hex(policy["witness_key"], 32) in {_hex(source.policy[k], 32) for k in
                                               ("producer_key", "reviewer_key")}:
            raise ValueError("capital witness capture key conflict")
    # Use the original report clock, not today's view of historical data.
    regenerated = regret.derive(plan, parent, parent_entry, captures,
                                as_of_ns=entry["report"]["as_of_ns"])
    if canonical_json(regenerated) != canonical_json(entry["report"]):
        raise ValueError("capital replay differs from archived evidence")
    return receipt(policy, pin, registry, reviewed_ns=reviewed_ns)


def verify_witness(payload: dict[str, Any], registry: Registry) -> tuple[str, str, int]:
    _fields(payload, {"schema", "authority", "receipt", "signature"})
    if (payload["schema"], payload["authority"]) != (REPLAY, "RESEARCH_ONLY"):
        raise ValueError("capital witness scope")
    supplied = payload["receipt"]
    policy_pin = digest(supplied["policy_sha256"])
    pin = digest(supplied["regret_plan_sha256"])
    policy = registry.capital_policies.get(policy_pin)
    if policy is None or policy_pin in registry.capital_results:
        raise ValueError("capital witness policy unavailable")
    if (policy_pin, pin) in registry.capital_witnesses:
        raise ValueError("capital witness already recorded")
    expected = receipt(policy, pin, registry, reviewed_ns=supplied["reviewed_ns"])
    if canonical_json(expected) != canonical_json(supplied):
        raise ValueError("capital witness replay commitment differs")
    try:
        Ed25519PublicKey.from_public_bytes(_hex(policy["witness_key"], 32)).verify(
            _hex(payload["signature"], 64), signing_bytes(supplied))
    except InvalidSignature as exc:
        raise ValueError("capital witness signature") from exc
    return policy_pin, pin, supplied["reviewed_ns"]


def _fraction(value: dict[str, int]) -> Fraction:
    return Fraction(value["numerator"], value["denominator"])


def _upper_tail(values: list[Fraction], mass_ppm: int) -> Fraction:
    """Exact fractional upper tail with equal case weights, not a VaR estimate."""
    mass = Fraction(len(values)*mass_ppm, SCALE)
    outstanding = mass
    loss = Fraction()
    for value in sorted(values, reverse=True):
        used = min(outstanding, Fraction(1))
        loss += used*value
        outstanding -= used
        if not outstanding:
            break
    return loss/mass


def assess(policy: dict[str, Any], registry: Registry, *, as_of_ns: int) -> dict[str, Any]:
    pin = stable_hash(policy)
    cutoff = policy["cutoff_ns"]
    integer(as_of_ns, cutoff, MAX_NS)
    flags: set[str] = set()
    cases: list[Fraction] = []
    cohort_means: list[Fraction] = []
    rows = []
    for rpin in policy["regret_plan_pins"]:
        details: list[dict[str, Any]] = []
        local: list[Fraction] = []
        entry = registry.regret_entries.get(rpin)
        witness = registry.capital_witnesses.get((pin, rpin))
        row_flags = []
        if entry is None or entry["review"]["reviewed_ns"] > cutoff:
            row_flags.append("REGRET_MISSING_AT_CUTOFF")
        elif witness is None or witness["receipt"]["reviewed_ns"] > cutoff:
            row_flags.append("REPLAY_WITNESS_MISSING_AT_CUTOFF")
        else:
            _, parent, parent_entry, _ = _replay_context(policy, rpin, registry)
            report = entry["report"]
            if report["status"] != "ECONOMIC_THRESHOLDS_MET_REVIEW_ONLY":
                row_flags.append("ECONOMIC_PARENT_UNQUALIFIED")
            _, roster = memory.validate_plan(parent)
            observation = _verify(parent["observer_key"], "observer", parent_entry["observation"])
            orders = {r["case"]: r for r in observation["orders"]}
            for row in report["rows"]:
                case = roster[row["case"]]
                order = orders.get(case.identity)
                parts = row["paper_cost_components_ppm"]
                if parts is None or row["paper_cost_ppm"] is None or order is None:
                    row_flags.append("INCOMPLETE_COST_CASE")
                    continue
                filled = Fraction(order["filled_quantity"], case.quantity)
                if filled*SCALE < policy["minimum_fill_ppm"]:
                    row_flags.append("FILL_FLOOR_BREACH")
                base = _fraction(row["paper_cost_ppm"])
                fee = _fraction(parts["declared_fee"])*Fraction(policy["fee_multiplier_ppm"]-SCALE,
                                                               SCALE)
                impact = filled*policy["filled_impact_ppm"]
                residual = (1-filled)*policy["unfilled_shock_ppm"]
                stressed = base+fee+impact+residual
                # No favorable-case netting of downside costs.
                downside = max(Fraction(), stressed)
                local.append(downside)
                details.append({"case": case.identity, "fill_fraction": _json_fraction(filled),
                                "base_cost_ppm": _json_fraction(base),
                                "fee_uplift_ppm": _json_fraction(fee),
                                "filled_impact_ppm": _json_fraction(impact),
                                "unfilled_shock_ppm": _json_fraction(residual),
                                "stressed_downside_cost_ppm": _json_fraction(downside)})
            if len(local) != len(roster):
                row_flags.append("INCOMPLETE_COHORT")
            else:
                cases.extend(local)
                cohort_means.append(sum(local, Fraction())/len(local))
        flags.update(row_flags)
        rows.append({"regret_plan_sha256": rpin, "flags": sorted(set(row_flags)), "cases": details})
    complete = len(cohort_means) == len(policy["regret_plan_pins"]) and len(cases) >= 5
    if not complete:
        flags.add("INCOMPLETE_CAPITAL_EVIDENCE")
    worst = max(cases) if complete else None
    tail = _upper_tail(cases, policy["tail_mass_ppm"]) if complete else None
    worst_cohort = max(cohort_means) if complete else None
    for name, value, field in (
            ("SINGLE_COST_BREACH", worst, "max_single_cost_ppm"),
            ("TAIL_COST_BREACH", tail, "max_tail_cost_ppm"),
            ("COHORT_MEAN_BREACH", worst_cohort, "max_cohort_mean_ppm")):
        if value is not None and value > policy[field]:
            flags.add(name)
    result = {"schema": RESULT, "authority": "RESEARCH_ONLY", "policy_sha256": pin,
              "as_of_ns": as_of_ns, "cutoff_ns": cutoff, "data_class": policy["data_class"],
              "rows": rows, "comparable_cases": len(cases), "flags": sorted(flags),
              "worst_single_downside_cost_ppm": _json_fraction(worst),
              "upper_tail_downside_cost_ppm": _json_fraction(tail),
              "worst_cohort_mean_downside_cost_ppm": _json_fraction(worst_cohort),
              "status": ("CAPITAL_COST_THRESHOLDS_MET_REVIEW_ONLY" if not flags
                         else "CAPITAL_COST_REVIEW_REQUIRED"),
              "portfolio_drawdown_modeled": False, "actual_market_impact_verified": False,
              "statistical_tail_risk_verified": False, "source_authenticity_verified": False,
              "certifies_performance": False, "authorizes_orders": False,
              "authorizes_model_promotion": False, "authorizes_training": False}
    return {**result, "report_sha256": stable_hash(result)}
