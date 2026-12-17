"""Original-message and observer-receipt corroboration without network access.

Discord snowflake time corroborates object creation, not original local
receipt or content authenticity. Only explicitly signed source evidence can
generate proposed reviewed roster dispositions.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_futures import identifier, integer
from .apex_roster import Disposition, Inventory
from .provenance import stable_hash

DISCORD_EPOCH_MS = 1_420_070_400_000


def snowflake_ms(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise ValueError("canonical Discord snowflake required")
    parsed = integer(int(value), 1, 2**64-1)
    return integer((parsed >> 22)+DISCORD_EPOCH_MS, 1, MAX_MS)


@dataclass(frozen=True, slots=True)
class Message:
    message_id: str
    channel_id: str
    guild_id: str
    created_ms: int
    edited_ms: int | None
    content_sha256: str
    source_record_sha256: str

    def __post_init__(self) -> None:
        if snowflake_ms(self.message_id) != self.created_ms:
            raise ValueError("message creation clock disagrees with snowflake")
        snowflake_ms(self.channel_id)
        snowflake_ms(self.guild_id)
        if self.edited_ms is not None:
            integer(self.edited_ms, self.created_ms, MAX_MS)
        digest(self.content_sha256)
        digest(self.source_record_sha256)


@dataclass(frozen=True, slots=True)
class Receipt:
    message_id: str
    observer_id: str
    received_ms: int
    sequence: int
    clock_error_ms: int
    observed_content_sha256: str
    capture_record_sha256: str

    def __post_init__(self) -> None:
        snowflake_ms(self.message_id)
        identifier(self.observer_id)
        integer(self.received_ms, 1, MAX_MS)
        integer(self.sequence, 1, 2**63-1)
        integer(self.clock_error_ms, 0, 60_000)
        digest(self.observed_content_sha256)
        digest(self.capture_record_sha256)


@dataclass(frozen=True, slots=True)
class ChannelBinding:
    archive_source: str
    guild_id: str
    channel_id: str

    def __post_init__(self) -> None:
        identifier(self.archive_source)
        snowflake_ms(self.guild_id)
        snowflake_ms(self.channel_id)


@dataclass(frozen=True, slots=True)
class Link:
    row: str
    message_id: str
    match_evidence_sha256: str

    def __post_init__(self) -> None:
        digest(self.row)
        snowflake_ms(self.message_id)
        digest(self.match_evidence_sha256)


@dataclass(frozen=True, slots=True)
class ReceiptPolicy:
    observer_id: str
    max_clock_error_ms: int
    maximum_latency_ms: int

    def __post_init__(self) -> None:
        identifier(self.observer_id)
        integer(self.max_clock_error_ms, 0, 60_000)
        integer(self.maximum_latency_ms, 1, 86_400_000)


@dataclass(frozen=True, slots=True)
class Corroboration:
    row: str
    message_id: str | None
    status: str
    earliest_receipt_ms: int | None
    latest_receipt_ms: int | None
    evidence_sha256: str | None


@dataclass(frozen=True, slots=True)
class BridgeReport:
    inventory_sha256: str
    source_claim_sha256: str
    observer_claim_sha256: str
    policy_sha256: str
    rows: tuple[Corroboration, ...]
    proposed_inclusions: tuple[Disposition, ...]
    report_sha256: str
    authority: str = "PROPOSED_SOURCE_REVIEW_ONLY"
    verifies_discord_api: bool = False
    authorizes_orders: bool = False


def corroborate(inventory: Inventory, messages: tuple[Message, ...], receipts: tuple[Receipt, ...],
                channels: tuple[ChannelBinding, ...], links: tuple[Link, ...],
                policy: ReceiptPolicy, source_claim: Claim, source_key: TrustKey,
                observer_claim: Claim, observer_key: TrustKey) -> BridgeReport:
    distinct_keys(source_key, observer_key)
    if len(messages) > 150_000 or len(receipts) > 150_000 or len(links) > 150_000:
        raise ValueError("source bridge bound")
    material_inventory = (inventory.files, inventory.total_rows, inventory.out_of_scope,
                          inventory.candidates, inventory.correlated_groups,
                          inventory.correlated_rows,
                          inventory.counts)
    if inventory.report_sha256 != stable_hash(("apex-inventory-v1", material_inventory)):
        raise ValueError("inventory digest mismatch")
    source_hash = stable_hash((inventory.report_sha256, messages, channels, links))
    observer_hash = stable_hash((policy.observer_id, receipts))
    verify(source_claim, source_key, "apex-original-message-export", "SOURCE_REVIEWER", source_hash)
    verify(observer_claim, observer_key, "apex-message-receipt-export", "SOURCE_OBSERVER",
           observer_hash)
    message_map = {m.message_id: m for m in messages}
    channel_map = {c.archive_source: c for c in channels}
    link_map = {item.row: item for item in links}
    inv = {r.identity: r for r in inventory.candidates}
    if (len(message_map) != len(messages) or len(channel_map) != len(channels)
            or len(link_map) != len(links) or not set(link_map) <= set(inv)
            or len(inv) != len(inventory.candidates)):
        raise ValueError("source bridge identity")
    by_message: dict[str, list[Receipt]] = defaultdict(list)
    last = 0
    for r in receipts:
        if r.observer_id != policy.observer_id or r.sequence <= last:
            raise ValueError("observer roster ordering")
        if r.received_ms > observer_claim.signed_ms:
            raise ValueError("observer claims future receipt")
        last = r.sequence
        by_message[r.message_id].append(r)
    # An archived message can map to multiple candidates; never decide which
    # one is original automatically. Reviewed duplicate dispositions are separate.
    link_count: dict[str, int] = defaultdict(int)
    for item in links:
        link_count[item.message_id] += 1
    rows: list[Corroboration] = []
    proposed: list[Disposition] = []
    for row in inventory.candidates:
        link = link_map.get(row.identity)
        message = message_map.get(link.message_id) if link else None
        channel = channel_map.get(row.source)
        state = "MISSING_ORIGINAL_LINK"
        low = high = None
        evidence = None
        if link is not None and message is not None:
            observations = by_message.get(message.message_id, [])
            if link_count[message.message_id] > 1:
                state = "DUPLICATE_REVIEW_REQUIRED"
            elif (channel is None or (channel.guild_id, channel.channel_id) !=
                  (message.guild_id, message.channel_id)):
                state = "CHANNEL_MISMATCH"
            elif (row.side is None or row.archive_start_ms is None or row.archive_end_ms is None
                  or not row.archive_start_ms <= message.created_ms < row.archive_end_ms
                  or message.created_ms > source_claim.signed_ms):
                state = "SOURCE_CLOCK_OR_THESIS_UNKNOWN"
            elif message.edited_ms is not None:
                # Edited exports cannot prove original text. Independent
                # revision history is required, not later message content.
                state = "EDIT_HISTORY_REQUIRED"
            elif len(observations) != 1:
                state = "MISSING_OR_AMBIGUOUS_RECEIPT"
            else:
                receipt = observations[0]
                low = receipt.received_ms-receipt.clock_error_ms
                high = receipt.received_ms+receipt.clock_error_ms
                if (receipt.clock_error_ms > policy.max_clock_error_ms
                        or low < message.created_ms or high > observer_claim.signed_ms
                        or high-message.created_ms > policy.maximum_latency_ms
                        or receipt.observed_content_sha256 != message.content_sha256):
                    state = "RECEIPT_OR_CONTENT_UNCERTAIN"
                else:
                    state = "CORROBORATED_FOR_REVIEW"
                    evidence = stable_hash((link, message, receipt, source_claim, observer_claim))
                    # Preserve conservative upper receipt bound, never invent a
                    # precise clock from an uncertain capture. Final approval
                    # still requires Wave V complete roster review.
                    proposed.append(Disposition(row.identity, "INCLUDE", message.message_id,
                                                message.created_ms, high, None, evidence,
                                                "CORROBORATED_UPPER_RECEIPT_BOUND"))
        rows.append(Corroboration(row.identity, link.message_id if link else None, state,
                                  low, high, evidence))
    material = (inventory.report_sha256, stable_hash(source_claim), stable_hash(observer_claim),
                stable_hash(policy), tuple(rows), tuple(proposed))
    return BridgeReport(*material, stable_hash(("apex-receipt-bridge-v1", material)))
