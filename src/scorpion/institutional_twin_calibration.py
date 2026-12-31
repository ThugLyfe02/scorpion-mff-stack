"""Frozen paper-vs-displayed-book calibration using independently signed declarations.

The observation key attests a declared paper broker record; it does not authenticate
the broker or prove actual market fills. No order, promotion or training pathway.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex
from .institutional_book import BookEvent
from .institutional_capture_research import _read_reviewed, _twin_from_reviewed
from .institutional_execution_twin import Scenario, _fraction
from .institutional_filings import MAX_NS
from .institutional_flow import MAX_PRICE
from .market_intelligence_assets import digest, integer, opaque
from .provenance import canonical_json, stable_hash

MAX_CASES = 128
MIN_COMPARABLE = 5


@dataclass(frozen=True, slots=True)
class CaptureSource:
    journal: Path
    policy: dict[str, Any]
    policy_pin: str
    external_head: str


def signing_bytes(role: str, payload: dict[str, Any]) -> bytes:
    if role not in ("supervisor", "observer"):
        raise ValueError("twin review role")
    return b"scorpion.twin-calibration.v1\0"+role.encode()+b"\0"+canonical_json(payload).encode()


def _verify(key: str, role: str, envelope: dict[str, Any]) -> dict[str, Any]:
    _fields(envelope, {"payload", "signature"})
    payload = envelope["payload"]
    if not isinstance(payload, dict):
        raise ValueError("calibration envelope payload")
    try:
        Ed25519PublicKey.from_public_bytes(_hex(key, 32)).verify(
            _hex(envelope["signature"], 64), signing_bytes(role, payload))
    except InvalidSignature as exc:
        raise ValueError("calibration signature") from exc
    return payload


def calibrate(plan_envelope: dict[str, Any], observer_envelope: dict[str, Any], *,
              plan_pin: str, supervisor_key: str, observer_key: str,
              account_pin: str, captures: dict[str, CaptureSource],
              as_of_ns: int) -> dict[str, Any]:
    """Recompute the twin for every predeclared case, never select only filled orders."""
    integer(as_of_ns, 1, MAX_NS)
    digest(account_pin)
    if _hex(supervisor_key, 32) == _hex(observer_key, 32):
        raise ValueError("distinct calibration keys required")
    plan = _verify(supervisor_key, "supervisor", plan_envelope)
    observed = _verify(observer_key, "observer", observer_envelope)
    _fields(plan, {"schema", "authority", "campaign", "account_pin", "data_class",
                   "frozen_ns", "cases"})
    if (plan["schema"], plan["authority"], plan["account_pin"]) != (
            "scorpion.twin-calibration-plan.v1", "RESEARCH_ONLY", account_pin):
        raise ValueError("calibration plan scope")
    if stable_hash(plan) != digest(plan_pin):
        raise ValueError("calibration plan pin")
    opaque(plan["campaign"])
    data_class = plan["data_class"]
    if data_class not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("calibration evidence class")
    freeze = integer(plan["frozen_ns"], 1, as_of_ns)
    if not isinstance(plan["cases"], list) or not 1 <= len(plan["cases"]) <= MAX_CASES:
        raise ValueError("calibration case bound")
    roster: dict[str, tuple[Scenario, str, str, str]] = {}
    clients: set[str] = set()
    source_pins: set[str] = set()
    previous_end = freeze
    for row in plan["cases"]:
        _fields(row, {"scenario", "client_order_sha256", "capture_policy_sha256", "mode"})
        scenario = Scenario(**row["scenario"])
        client = digest(row["client_order_sha256"])
        capture_pin = digest(row["capture_policy_sha256"])
        mode = row["mode"]
        if (scenario.identity in roster or client in clients
                or mode not in ("AGGRESSIVE", "PASSIVE")
                or scenario.decision_ns <= previous_end):
            raise ValueError("calibration roster reuse or overlap")
        end = scenario.decision_ns+scenario.delay_ns+scenario.wait_ns
        integer(end, scenario.decision_ns+1, as_of_ns)
        previous_end = end
        clients.add(client)
        source_pins.add(capture_pin)
        roster[scenario.identity] = (scenario, client, capture_pin, mode)
    if set(captures) != source_pins or len(captures) > 16:
        raise ValueError("calibration capture roster")
    _fields(observed, {"schema", "authority", "account_pin", "plan_sha256", "data_class",
                       "observed_ns", "working_orders", "positions", "orders"})
    if (observed["schema"], observed["authority"], observed["account_pin"],
            observed["plan_sha256"], observed["data_class"]) != (
            "scorpion.twin-calibration-observation.v1", "RESEARCH_ONLY", account_pin,
            plan_pin, data_class):
        raise ValueError("calibration observation scope")
    observed_ns = integer(observed["observed_ns"], previous_end, as_of_ns)
    integer(observed["working_orders"], 0, 10000)
    integer(observed["positions"], 0, 10000)
    if not isinstance(observed["orders"], list) or len(observed["orders"]) > len(roster):
        raise ValueError("calibration order bound")
    orders = {}
    broker_ids: set[str] = set()
    evidence_ids: set[str] = set()
    for row in observed["orders"]:
        _fields(row, {"case", "client_order_sha256", "broker_order_sha256", "source_sha256",
                      "instrument", "side", "requested_quantity", "filled_quantity",
                      "average_price_nano", "submitted_ns", "terminal_ns", "status"})
        case = opaque(row["case"])
        if case in orders or case not in roster:
            raise ValueError("calibration foreign or duplicate order")
        scenario, client, _, _ = roster[case]
        broker = digest(row["broker_order_sha256"])
        source = digest(row["source_sha256"])
        digest(row["client_order_sha256"])
        quantity = integer(row["requested_quantity"], 1, scenario.quantity)
        if (row["client_order_sha256"], row["instrument"], row["side"], quantity) != (
                client, scenario.instrument, scenario.side, scenario.quantity):
            raise ValueError("calibration order identity mismatch")
        if broker in broker_ids or source in evidence_ids:
            raise ValueError("calibration reused external evidence")
        broker_ids.add(broker)
        evidence_ids.add(source)
        filled = integer(row["filled_quantity"], 0, quantity)
        status = row["status"]
        if status not in ("FILLED", "CANCELED", "EXPIRED", "REJECTED"):
            raise ValueError("calibration order not terminal")
        if ((status == "FILLED") != (filled == quantity)
                or (status == "REJECTED" and filled != 0)):
            raise ValueError("calibration contradictory terminal quantity")
        if filled:
            price = integer(row["average_price_nano"], 1, MAX_PRICE)
            if (scenario.side == "BUY" and price > scenario.limit_nano
                    or scenario.side == "SELL" and price < scenario.limit_nano):
                raise ValueError("calibration limit violation")
        elif row["average_price_nano"] is not None:
            raise ValueError("calibration price on zero fill")
        arrival = scenario.decision_ns+scenario.delay_ns
        end = arrival+scenario.wait_ns
        submitted = integer(row["submitted_ns"], arrival, arrival)
        integer(row["terminal_ns"], submitted, min(end, observed_ns))
        orders[case] = row

    # Verify and read each capture once, then replay a bounded workload.
    # The immutable signed snapshot is reused across its matched cases.
    snapshots: dict[str, tuple[dict[str, Any], tuple[BookEvent, ...]]] = {}
    record_count = replay_work = 0
    for capture_pin, source_spec in captures.items():
        if source_spec.policy_pin != capture_pin:
            raise ValueError("calibration capture pin mismatch")
        admission, _, _, books = _read_reviewed(source_spec.journal, source_spec.policy,
                                               capture_pin, source_spec.external_head, as_of_ns)
        record_count += admission["records"]
        replay_work += len(books)*sum(1 for row in roster.values() if row[2] == capture_pin)
        if record_count > 200_000 or replay_work > 1_000_000:
            raise ValueError("calibration replay workload bound")
        snapshots[capture_pin] = admission, books
    rows = []
    point_errors: list[Fraction] = []
    interval_errors: list[Fraction] = []
    comparable = 0
    blockers: set[str] = set()
    if observed["positions"] or observed["working_orders"]:
        blockers.add("DECLARED_ACCOUNT_NOT_FLAT")
    for case, (scenario, _, capture_pin, mode) in roster.items():
        source_spec = captures[capture_pin]
        admission, books = snapshots[capture_pin]
        derivation = _twin_from_reviewed(admission, books, source_spec.policy, capture_pin,
                                        source_spec.external_head, scenario, as_of_ns)
        if (derivation["data_class"] == "SYNTHETIC") != (data_class == "SYNTHETIC"):
            raise ValueError("calibration mixed data classes")
        result = derivation["result"]
        order = orders.get(case)
        observed_quantity = None if order is None else order["filled_quantity"]
        model_low = model_high = None
        error = None
        if mode == "AGGRESSIVE" and result["status"] == "DISPLAYED_DEPTH_SCENARIO":
            model_low = model_high = result["aggressive"]["displayed_quantity"]
        elif mode == "PASSIVE" and result["status"] == "PASSIVE_QUEUE_SENSITIVITY":
            model_low = result["passive"]["no_cancellation_credit_quantity"]
            model_high = result["passive"]["cancellation_credit_quantity"]
        if order is None:
            blockers.add("MISSING_TERMINAL_OBSERVATION")
        elif order["status"] == "REJECTED":
            # Rejection is operational, not a liquidity observation.
            blockers.add("REJECTED_ORDER_NOT_COMPARABLE")
        elif model_low is None or model_high is None:
            blockers.add("TWIN_ABSTAIN_OR_MODE_MISMATCH")
        else:
            assert observed_quantity is not None
            comparable += 1
            error = Fraction(max(model_low-observed_quantity, observed_quantity-model_high, 0),
                             scenario.quantity)
            interval_errors.append(error)
            if model_low == model_high:
                point_errors.append(Fraction(observed_quantity-model_low, scenario.quantity))
        rows.append({"case": case, "mode": mode, "requested_quantity": scenario.quantity,
                     "observed_quantity": observed_quantity, "modeled_low_quantity": model_low,
                     "modeled_high_quantity": model_high, "distance_from_sensitivity_fraction":
                     None if error is None else _fraction(error),
                     "derivation_sha256": derivation["report_sha256"],
                     "order_source_sha256": None if order is None else order["source_sha256"]})
    if comparable < MIN_COMPARABLE:
        blockers.add("INSUFFICIENT_COMPARABLE_CASES")
    # No favorable-subset aggregate. Include every case or abstain.
    complete = not blockers and comparable == len(roster)
    report = {"schema": "scorpion.twin-calibration.v1", "authority": "RESEARCH_ONLY",
              "plan_sha256": plan_pin, "observation_sha256": stable_hash(observed),
              "data_class": data_class, "as_of_ns": as_of_ns,
              "cases": len(roster), "observations": len(orders), "comparable": comparable,
              "rows": rows, "blockers": sorted(blockers),
              "mean_sensitivity_distance": _fraction(sum(interval_errors, Fraction())/comparable)
              if complete else None,
              "mean_point_signed_error": _fraction(sum(point_errors, Fraction())/len(point_errors))
              if complete and len(point_errors) == comparable else None,
              "empirical_market_fills_verified": False, "broker_authenticity_verified": False,
              "authorizes_orders": False, "authorizes_training": False,
              "authorizes_model_promotion": False, "certifies_performance": False}
    return {**report, "report_sha256": stable_hash(report)}
