"""Shared validation for fresh independently signed screenshot quote evidence."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .execution_meta_labels import _fields
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash
from .screenshot_trade_intelligence import SCALE, _signed


@dataclass(frozen=True, slots=True)
class QuoteReceipt:
    quote_sha256: str
    event_ns: int
    decision_ns: int
    expires_ns: int
    ask_microusd: int
    ask_size: int
    envelope_json: str

    def journal_record(self) -> dict[str, object]:
        return {"quote_sha256": self.quote_sha256, "event_ns": self.event_ns,
                "decision_ns": self.decision_ns, "expires_ns": self.expires_ns,
                "envelope_json": self.envelope_json}


def validate_refresh(
    policy: dict[str, Any], report: dict[str, Any], envelope: dict[str, Any], *,
    clock_ns: int, limit_microusd: int, minimum_size: int,
    excluded_quotes: set[str], after_ns: int,
) -> QuoteReceipt:
    """Reject stale, reused or uneconomic quotes; never extend the source lifetime."""
    candidate = report["candidate"]
    if candidate is None or policy["data_class"] != "DECLARED_EXTERNAL_PAPER":
        raise ValueError("external screenshot candidate required")
    clock = integer(clock_ns, 1, MAX_NS)
    quote = _signed(envelope, policy["quote_key"], "QUOTE")
    _fields(quote, {"policy_sha256", "source_sha256", "contract_key", "quote_id_sha256",
                    "data_class", "event_ns", "known_ns", "bid_microusd", "ask_microusd",
                    "ask_size", "multiplier", "session_open"})
    if (quote["policy_sha256"], quote["source_sha256"], quote["contract_key"],
            quote["data_class"]) != (stable_hash(policy), report["source_sha256"],
                                     candidate["contract_key"], policy["data_class"]):
        raise ValueError("refresh quote evidence mismatch")
    quote_id = digest(quote["quote_id_sha256"])
    if quote_id in excluded_quotes:
        raise ValueError("refresh quote reused or quarantined")
    event = integer(quote["event_ns"], max(report["as_of_ns"], after_ns)+1, clock)
    integer(quote["known_ns"], event, clock)
    bid = integer(quote["bid_microusd"], 1, 10**12)
    ask = integer(quote["ask_microusd"], bid, 10**12)
    size = integer(quote["ask_size"], minimum_size, 10**6)
    integer(quote["multiplier"], 100, 100)
    expiry = min(policy["expires_ns"], report["source_ns"]+policy["max_source_age_ns"],
                 event+policy["max_quote_age_ns"])
    if (quote["session_open"] is not True or clock >= expiry
            or ask > min(limit_microusd, candidate["limit_microusd"])
            or (ask-bid)*2*SCALE > policy["max_spread_ppm"]*(ask+bid)):
        raise ValueError("refresh quote stale, illiquid or outside reserved limit")
    raw = canonical_json(envelope)
    if len(raw.encode()) > 16_384:
        raise ValueError("quote receipt byte bound")
    return QuoteReceipt(quote_id, event, clock, expiry, ask, size, raw)
