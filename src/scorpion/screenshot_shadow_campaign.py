"""Prospectively bounded, local hypothetical screenshot execution campaign.

No broker, real order, fill observation, position liquidation, or money authority.
All assumed fills are debited at the declared touch, never treated as evidence of alpha.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import institutional_integrity as integrity
from .execution_meta_labels import _fields
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

if TYPE_CHECKING:
    from .institutional_asset_journal import Registry

POLICY = "scorpion.screenshot-shadow-campaign.v1"
BOOK = "scorpion.screenshot-shadow-book.v1"
AUTO = "scorpion.screenshot-shadow-auto-input.v1"
STATUS = "scorpion.screenshot-shadow-status-input.v1"


def register(policy: dict[str, Any], registry: Registry) -> int:
    _fields(policy, {"schema", "authority", "screenshot_policy_sha256", "frozen_ns",
                     "expires_ns", "max_entries", "max_total_debit_microusd",
                     "max_total_contracts"})
    if (policy["schema"], policy["authority"]) != (POLICY, "RESEARCH_ONLY"):
        raise ValueError("shadow campaign scope")
    source = registry.screenshot_policy
    if source is None or policy["screenshot_policy_sha256"] != stable_hash(source):
        raise ValueError("shadow campaign screenshot policy")
    if registry.screenshot_results or registry.screenshot_shadow_policy is not None:
        raise ValueError("shadow campaign must be precommitted before screenshot evidence")
    frozen = integer(policy["frozen_ns"], max(registry.last_clock, source["frozen_ns"]),
                     source["expires_ns"]-1)
    integer(policy["expires_ns"], frozen+1, source["expires_ns"])
    integer(policy["max_entries"], 1, 100)
    integer(policy["max_total_debit_microusd"], 1, 10**13)
    integer(policy["max_total_contracts"], 1, 1000)
    return frozen


def book(entry: dict[str, Any], registry: Registry) -> dict[str, Any]:
    _fields(entry, {"schema", "authority", "campaign_sha256", "evidence_sha256", "as_of_ns"})
    policy = registry.screenshot_shadow_policy
    if policy is None or (entry["schema"], entry["authority"], entry["campaign_sha256"]) != (
            BOOK, "RESEARCH_ONLY", stable_hash(policy)):
        raise ValueError("shadow campaign not registered")
    clock = integer(entry["as_of_ns"], max(policy["frozen_ns"], registry.last_clock),
                    policy["expires_ns"]-1)
    pin = digest(entry["evidence_sha256"])
    report = registry.screenshot_results.get(pin)
    if report is None or pin in registry.screenshot_shadow_bookings:
        raise ValueError("shadow evidence absent or consumed")
    candidate = report["candidate"]
    if candidate is None or report["source_ns"] < policy["frozen_ns"]:
        raise ValueError("shadow evidence not prospectively eligible")
    if clock >= candidate["expires_ns"]:
        raise ValueError("shadow candidate expired")
    blocked = integrity.blocked(registry)
    if pin in blocked or candidate["intent_id"] in blocked or stable_hash(policy) in blocked:
        raise ValueError("shadow evidence quarantined")
    quantity = candidate["quantity"]
    debit = candidate["estimated_max_debit_microusd"]
    total = sum(r["assumed_debit_microusd"] for r in registry.screenshot_shadow_bookings.values())
    count = sum(r["quantity"] for r in registry.screenshot_shadow_bookings.values())
    if (len(registry.screenshot_shadow_bookings) >= policy["max_entries"]
            or total+debit > policy["max_total_debit_microusd"]
            or count+quantity > policy["max_total_contracts"]):
        raise ValueError("shadow campaign budget exhausted")
    result = {"schema": "scorpion.screenshot-shadow-booking.v1", "authority": "RESEARCH_ONLY",
              "campaign_sha256": entry["campaign_sha256"], "evidence_sha256": pin,
              "intent_id": candidate["intent_id"], "as_of_ns": clock,
              "contract_key": candidate["contract_key"], "quantity": quantity,
              "assumed_price_microusd": candidate["limit_microusd"], "assumed_debit_microusd": debit,
              "assumption": "DECLARED_ASK_TOUCH_FULL_FILL_NOT_OBSERVED",
              "actual_fill_verified": False, "authorizes_orders": False,
              "authorizes_live_trading": False}
    return {**result, "report_sha256": stable_hash(result)}


def auto(entry: dict[str, Any], registry: Registry) -> dict[str, Any]:
    """Evaluate and book in one journal transaction, retaining denied observations."""
    _fields(entry, {"schema", "authority", "campaign_sha256", "evidence"})
    campaign = registry.screenshot_shadow_policy
    if campaign is None or (entry["schema"], entry["authority"], entry["campaign_sha256"]) != (
            AUTO, "RESEARCH_ONLY", stable_hash(campaign)):
        raise ValueError("auto shadow campaign binding")
    from . import screenshot_trade_intelligence as screenshot

    evidence = entry["evidence"]
    if registry.screenshot_policy is None:
        raise ValueError("screenshot policy absent")
    result = screenshot.evaluate(registry.screenshot_policy, evidence)
    registry.consume(evidence)
    pin = result["report_sha256"]
    booking = None
    disposition = "ABSTAIN"
    if result["candidate"] is not None:
        try:
            booking = book({"schema": BOOK, "authority": "RESEARCH_ONLY",
                            "campaign_sha256": entry["campaign_sha256"], "evidence_sha256": pin,
                            "as_of_ns": result["as_of_ns"]}, registry)
        except ValueError:
            disposition = "CAMPAIGN_GATE_REFUSED"
        else:
            registry.screenshot_shadow_bookings[pin] = booking
            disposition = "HYPOTHETICAL_ENTRY_BOOKED"
    output = {"schema": "scorpion.screenshot-auto-shadow-report.v1", "authority": "RESEARCH_ONLY",
              "as_of_ns": result["as_of_ns"], "evidence": result, "booking": booking,
              "status": disposition, "authorizes_orders": False, "actual_fill_verified": False}
    return {**output, "report_sha256": stable_hash(output)}


def status(registry: Registry, *, head: str, as_of_ns: int) -> dict[str, Any]:
    policy = registry.screenshot_shadow_policy
    if policy is None:
        raise ValueError("shadow campaign missing")
    clock = integer(as_of_ns, registry.last_clock, MAX_NS)
    blocked = integrity.blocked(registry)
    rows = []
    for pin, booking in sorted(registry.screenshot_shadow_bookings.items()):
        isolated = pin in blocked or booking["report_sha256"] in blocked
        rows.append({**booking, "quarantined": isolated})
    total = sum(row["assumed_debit_microusd"] for row in rows)
    output = {"schema": "scorpion.screenshot-shadow-status.v1", "authority": "RESEARCH_ONLY",
              "journal_head": digest(head), "as_of_ns": clock, "rows": rows,
              "assumed_debit_microusd": total,
              "unspent_budget_microusd": policy["max_total_debit_microusd"]-total,
              "actual_broker_position_verified": False, "actual_fill_verified": False,
              "authorizes_orders": False, "authorizes_live_trading": False}
    return {**output, "report_sha256": stable_hash(output)}
