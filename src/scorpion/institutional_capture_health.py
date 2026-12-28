"""Adversarial data-quality monitoring for a verified private capture checkpoint.

No inferred perpetrator, manipulation allegation, or execution instruction.
Detect observable integrity and timeliness symptoms; absence of a symptom is
not proof of complete market coverage or healthy vendor infrastructure.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .execution_meta_labels import _fields
from .institutional_capture_research import _read_reviewed
from .institutional_capture_spool import MAX_RECORDS, MAX_SEGMENTS, MAX_TOTAL_BYTES
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash


def inspect(path: Path, policy: dict[str, Any], pin: str, expected: str, *,
            health_policy: dict[str, Any], health_pin: str, as_of_ns: int) -> dict[str, Any]:
    _fields(health_policy, {"schema", "authority", "capture_policy_sha256",
                            "max_review_age_ns", "max_knowledge_age_ns",
                            "max_effective_delay_ns", "minimum_quote_count",
                            "max_capacity_ppm"})
    if (health_policy["schema"], health_policy["authority"], stable_hash(health_policy),
            health_policy["capture_policy_sha256"]) != (
            "scorpion.capture-health-policy.v1", "RESEARCH_ONLY", digest(health_pin), pin):
        raise ValueError("capture health policy binding")
    integer(as_of_ns, 1, MAX_NS)
    for field in ("max_review_age_ns", "max_knowledge_age_ns", "max_effective_delay_ns"):
        integer(health_policy[field], 1, MAX_NS)
    min_quotes = integer(health_policy["minimum_quote_count"], 1, MAX_RECORDS)
    capacity = integer(health_policy["max_capacity_ppm"], 1, 1_000_000)
    admission, prints, quotes, books = _read_reviewed(path, policy, pin, expected, as_of_ns)
    flags = set()
    last_review = admission["last_review_ns"]
    last_known = admission["last_knowledge_ns"]
    if not last_review or as_of_ns-last_review > health_policy["max_review_age_ns"]:
        flags.add("REVIEW_STALE_OR_ABSENT")
    if not last_known or as_of_ns-last_known > health_policy["max_knowledge_age_ns"]:
        flags.add("CAPTURE_STALE_OR_ABSENT")
    effective_delays = [e.known_ns-e.event_ns for e in prints]
    effective_delays.extend(e.known_ns-e.event_ns for e in quotes)
    effective_delays.extend(e.known_ns-e.event_ns for e in books)
    delayed = sum(d > health_policy["max_effective_delay_ns"] for d in effective_delays)
    if delayed:
        flags.add("REVIEWED_AVAILABILITY_DELAY")
    if len(quotes) < min_quotes:
        flags.add("QUOTE_COVERAGE_INSUFFICIENT")
    # Count contradictory quotes without guessing which one is correct.
    quote_states: dict[int, tuple[int, int, int, int]] = {}
    conflicts: set[int] = set()
    for quote in quotes:
        value = quote.bid_nano, quote.ask_nano, quote.bid_size, quote.ask_size
        if quote.event_ns in quote_states and quote_states[quote.event_ns] != value:
            conflicts.add(quote.event_ns)
        quote_states[quote.event_ns] = value
    locked = sum(q.bid_nano >= q.ask_nano for q in quotes)
    if conflicts:
        flags.add("CONFLICTING_SAME_EVENT_QUOTES")
    if locked:
        flags.add("LOCKED_OR_CROSSED_QUOTE")
    for field, bound in (("records", MAX_RECORDS), ("segments", MAX_SEGMENTS),
                         ("normalized_bytes", MAX_TOTAL_BYTES)):
        if admission[field]*1_000_000 >= bound*capacity:
            flags.add("CAPTURE_CAPACITY_REVIEW")
    if as_of_ns > policy["valid_until_ns"]:
        flags.add("CAPTURE_POLICY_EXPIRED")
    report = {"schema": "scorpion.capture-health.v1", "authority": "RESEARCH_ONLY",
              "capture_report_sha256": admission["report_sha256"], "capture_head": expected,
              "health_policy_sha256": health_pin, "as_of_ns": as_of_ns,
              "records": admission["records"], "quotes": len(quotes), "prints": len(prints),
              "book_events": len(books), "delayed_records": delayed,
              "conflicting_quote_timestamps": len(conflicts), "locked_or_crossed_quotes": locked,
              "flags": sorted(flags), "status": "REVIEW_REQUIRED" if flags
              else "NO_CONFIGURED_QUALITY_FLAG_OBSERVED",
              "coverage_complete": False, "vendor_authenticity_verified": False,
              "manipulation_verified": False, "authorizes_orders": False,
              "authorizes_model_promotion": False, "authorizes_redistribution": False}
    return {**report, "report_sha256": stable_hash(report)}
