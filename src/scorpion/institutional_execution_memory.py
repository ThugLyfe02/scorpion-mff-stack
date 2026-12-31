"""Signed private execution-learning archive contracts.

Archive review keys attest a recomputed report, not broker source authenticity.
Calibration reports remain diagnostics, not a training or execution authority.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex
from .institutional_execution_twin import Scenario, _fraction
from .institutional_filings import MAX_NS
from .institutional_flow import MAX_PRICE
from .institutional_twin_calibration import MAX_CASES, MIN_COMPARABLE, _verify
from .market_intelligence_assets import digest, integer, opaque
from .provenance import canonical_json, stable_hash

PLAN = "scorpion.execution-memory-plan.v1"
RESULT = "scorpion.execution-memory-result.v1"


def archive_signing_bytes(payload: dict[str, Any]) -> bytes:
    return b"scorpion.execution-memory.review.v1\0"+canonical_json(payload).encode()


def validate_plan(entry: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Scenario]]:
    _fields(entry, {"schema", "authority", "plan", "plan_pin", "supervisor_key",
                    "observer_key", "archive_reviewer_key", "account_pin", "model_revision_sha256"})
    if (entry["schema"], entry["authority"]) != (PLAN, "RESEARCH_ONLY"):
        raise ValueError("execution memory plan scope")
    keys = [_hex(entry[k], 32) for k in ("supervisor_key", "observer_key", "archive_reviewer_key")]
    if len(set(keys)) != len(keys):
        raise ValueError("distinct execution review keys required")
    digest(entry["model_revision_sha256"])
    plan = _verify(entry["supervisor_key"], "supervisor", entry["plan"])
    _fields(plan, {"schema", "authority", "campaign", "account_pin", "data_class",
                   "frozen_ns", "cases"})
    if (plan["schema"], plan["authority"], plan["account_pin"], stable_hash(plan)) != (
            "scorpion.twin-calibration-plan.v1", "RESEARCH_ONLY",
            digest(entry["account_pin"]), digest(entry["plan_pin"])):
        raise ValueError("execution memory calibration plan binding")
    opaque(plan["campaign"])
    if plan["data_class"] not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("execution memory data class")
    prior_end = integer(plan["frozen_ns"], 1, MAX_NS)
    if not isinstance(plan["cases"], list) or not 1 <= len(plan["cases"]) <= MAX_CASES:
        raise ValueError("execution memory case bound")
    scenarios: dict[str, Scenario] = {}
    clients: set[str] = set()
    for row in plan["cases"]:
        _fields(row, {"scenario", "client_order_sha256", "capture_policy_sha256", "mode"})
        s = Scenario(**row["scenario"])
        client = digest(row["client_order_sha256"])
        digest(row["capture_policy_sha256"])
        if (s.identity in scenarios or client in clients or s.decision_ns <= prior_end
                or row["mode"] not in ("AGGRESSIVE", "PASSIVE")):
            raise ValueError("execution memory case overlap or reuse")
        prior_end = integer(s.decision_ns+s.delay_ns+s.wait_ns, s.decision_ns+1, MAX_NS)
        scenarios[s.identity] = s
        clients.add(client)
    return plan, scenarios


def verify_result(entry: dict[str, Any], registered: dict[str, Any]) -> tuple[
        dict[str, Any], set[str], set[str]]:
    """Verify all identities, signatures, aggregate arithmetic and authority fields.

    Original capture replay is performed by the operator CLI before archival;
    journal replay verifies the independent review signature binding that report.
    """
    _fields(entry, {"schema", "authority", "memory_plan_sha256", "observation", "report",
                    "archive_review", "archive_signature"})
    if (entry["schema"], entry["authority"], entry["memory_plan_sha256"]) != (
            RESULT, "RESEARCH_ONLY", stable_hash(registered)):
        raise ValueError("execution memory result plan binding")
    plan, scenarios = validate_plan(registered)
    observed = _verify(registered["observer_key"], "observer", entry["observation"])
    report, review = entry["report"], entry["archive_review"]
    _fields(observed, {"schema", "authority", "account_pin", "plan_sha256", "data_class",
                       "observed_ns", "working_orders", "positions", "orders"})
    _fields(report, {"schema", "authority", "plan_sha256", "observation_sha256", "data_class",
                     "as_of_ns", "cases", "observations", "comparable", "rows", "blockers",
                     "mean_sensitivity_distance", "mean_point_signed_error",
                     "empirical_market_fills_verified", "broker_authenticity_verified",
                     "authorizes_orders", "authorizes_training", "authorizes_model_promotion",
                     "certifies_performance", "report_sha256"})
    if (observed["schema"], observed["authority"], observed["account_pin"],
            observed["plan_sha256"], observed["data_class"]) != (
            "scorpion.twin-calibration-observation.v1", "RESEARCH_ONLY", plan["account_pin"],
            registered["plan_pin"], plan["data_class"]):
        raise ValueError("execution memory observation scope")
    if (report["schema"], report["authority"], report["plan_sha256"],
            report["observation_sha256"], report["data_class"]) != (
            "scorpion.twin-calibration.v1", "RESEARCH_ONLY", registered["plan_pin"],
            stable_hash(observed), plan["data_class"]):
        raise ValueError("execution memory report scope")
    if any(report[k] is not False for k in (
        "empirical_market_fills_verified", "broker_authenticity_verified", "authorizes_orders",
        "authorizes_training", "authorizes_model_promotion", "certifies_performance",
    )) or stable_hash({k: v for k, v in report.items() if k != "report_sha256"}) != digest(
        report["report_sha256"]
    ):
        raise ValueError("execution memory report integrity")
    _fields(review, {"schema", "memory_plan_sha256", "report_sha256", "reviewed_ns", "decision"})
    if (review["schema"], review["memory_plan_sha256"], review["report_sha256"],
            review["decision"]) != (
            "scorpion.execution-memory-review.v1", stable_hash(registered),
            report["report_sha256"], "ADMIT_RESEARCH_DIAGNOSTIC"):
        raise ValueError("execution archive review binding")
    end = max(s.decision_ns+s.delay_ns+s.wait_ns for s in scenarios.values())
    clock = integer(report["as_of_ns"], end, MAX_NS)
    integer(review["reviewed_ns"], clock, MAX_NS)
    observed_ns = integer(observed["observed_ns"], end, clock)
    positions = integer(observed["positions"], 0, 10000)
    working = integer(observed["working_orders"], 0, 10000)
    if not isinstance(observed["orders"], list) or len(observed["orders"]) > len(scenarios):
        raise ValueError("execution memory order bound")
    original = {r["scenario"]["identity"]: r for r in plan["cases"]}
    orders: dict[str, dict[str, Any]] = {}
    brokers: set[str] = set()
    sources: set[str] = set()
    for row in observed["orders"]:
        _fields(row, {"case", "client_order_sha256", "broker_order_sha256", "source_sha256",
                      "instrument", "side", "requested_quantity", "filled_quantity",
                      "average_price_nano", "submitted_ns", "terminal_ns", "status"})
        case = opaque(row["case"])
        if case not in scenarios or case in orders:
            raise ValueError("execution memory foreign or duplicate observation")
        s = scenarios[case]
        broker, source = digest(row["broker_order_sha256"]), digest(row["source_sha256"])
        if (broker in brokers or source in sources
                or (row["client_order_sha256"], row["instrument"], row["side"],
                    integer(row["requested_quantity"], 1, s.quantity)) != (
                    original[case]["client_order_sha256"], s.instrument, s.side, s.quantity)):
            raise ValueError("execution memory order identity")
        fill = integer(row["filled_quantity"], 0, s.quantity)
        status = row["status"]
        if (status not in ("FILLED", "CANCELED", "EXPIRED", "REJECTED")
                or (status == "FILLED") != (fill == s.quantity)
                or (status == "REJECTED" and fill)):
            raise ValueError("execution memory terminal order")
        if fill:
            price = integer(row["average_price_nano"], 1, MAX_PRICE)
            if (s.side == "BUY" and price > s.limit_nano
                    or s.side == "SELL" and price < s.limit_nano):
                raise ValueError("execution memory limit violation")
        elif row["average_price_nano"] is not None:
            raise ValueError("execution memory zero-fill price")
        arrival = s.decision_ns+s.delay_ns
        integer(row["submitted_ns"], arrival, arrival)
        integer(row["terminal_ns"], arrival, min(arrival+s.wait_ns, observed_ns))
        brokers.add(broker)
        sources.add(source)
        orders[case] = row
    if (integer(report["cases"], 1, MAX_CASES) != len(scenarios)
            or integer(report["observations"], 0, len(scenarios)) != len(orders)
            or not isinstance(report["rows"], list) or len(report["rows"]) != len(scenarios)):
        raise ValueError("execution memory row coverage")
    seen: set[str] = set()
    derivations: set[str] = set()
    errors: list[Fraction] = []
    points: list[Fraction] = []
    blockers = {"DECLARED_ACCOUNT_NOT_FLAT"} if positions or working else set()
    for row in report["rows"]:
        _fields(row, {"case", "mode", "requested_quantity", "observed_quantity",
                      "modeled_low_quantity", "modeled_high_quantity",
                      "distance_from_sensitivity_fraction", "derivation_sha256",
                      "order_source_sha256"})
        case = opaque(row["case"])
        if case in seen or case not in scenarios:
            raise ValueError("execution memory report case reuse")
        seen.add(case)
        s = scenarios[case]
        if (row["mode"], integer(row["requested_quantity"], 1, s.quantity)) != (
                original[case]["mode"], s.quantity):
            raise ValueError("execution memory report case binding")
        derivation = digest(row["derivation_sha256"])
        if derivation in derivations:
            raise ValueError("execution memory derivation reuse")
        derivations.add(derivation)
        order = orders.get(case)
        quantity = None if order is None else order["filled_quantity"]
        observed_source = None if order is None else order["source_sha256"]
        if (canonical_json(row["observed_quantity"]) != canonical_json(quantity)
                or row["order_source_sha256"] != observed_source):
            raise ValueError("execution memory observed quantity binding")
        low, high = row["modeled_low_quantity"], row["modeled_high_quantity"]
        if (low is None) != (high is None):
            raise ValueError("execution memory partial modeled range")
        if low is not None:
            integer(low, 0, s.quantity)
            integer(high, low, s.quantity)
        expected = None
        if order is None:
            blockers.add("MISSING_TERMINAL_OBSERVATION")
        elif order["status"] == "REJECTED":
            blockers.add("REJECTED_ORDER_NOT_COMPARABLE")
        elif low is None or high is None:
            blockers.add("TWIN_ABSTAIN_OR_MODE_MISMATCH")
        else:
            assert quantity is not None
            error = Fraction(max(low-quantity, quantity-high, 0), s.quantity)
            errors.append(error)
            expected = _fraction(error)
            if low == high:
                points.append(Fraction(quantity-low, s.quantity))
        if canonical_json(row["distance_from_sensitivity_fraction"]) != canonical_json(expected):
            raise ValueError("execution memory row error mismatch")
    if len(errors) < MIN_COMPARABLE:
        blockers.add("INSUFFICIENT_COMPARABLE_CASES")
    complete = not blockers and len(errors) == len(scenarios)
    mean = _fraction(sum(errors, Fraction())/len(errors)) if complete else None
    point = _fraction(sum(points, Fraction())/len(points)) if complete and len(points) == len(
        errors) else None
    if (integer(report["comparable"], 0, len(scenarios)), report["blockers"],
            canonical_json(report["mean_sensitivity_distance"]),
            canonical_json(report["mean_point_signed_error"])) != (
            len(errors), sorted(blockers), canonical_json(mean), canonical_json(point)):
        raise ValueError("execution memory aggregate mismatch")
    try:
        Ed25519PublicKey.from_public_bytes(_hex(registered["archive_reviewer_key"], 32)).verify(
            _hex(entry["archive_signature"], 64), archive_signing_bytes(review))
    except InvalidSignature as exc:
        raise ValueError("execution memory independent review signature") from exc
    return report, brokers, sources
