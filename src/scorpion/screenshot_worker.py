"""Single-event coordinator for the private screenshot shadow campaign.

The caller owns authorized message capture, independent signer and quote
services, and the external CAS journal head. No broker API is imported.
"""
from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from . import institutional_integrity as integrity
from . import screenshot_shadow_campaign as shadow
from . import screenshot_trade_intelligence as screen
from .config import CHANNELS, GUILD_ID
from .execution_meta_labels import _fields
from .institutional_asset_journal import _scan
from .institutional_filings import MAX_NS
from .institutional_memory_cli import run
from .market_asset_memory import _connect
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

OCRSigner = Callable[[dict[str, Any]], str]
QuoteProvider = Callable[[str, str, str], dict[str, Any] | None]
Recognizer = Callable[[bytes], dict[str, Any]]


def process(
    path: Path, expected_head: str, image: bytes, source_envelope: dict[str, Any], *,
    sign_ocr: OCRSigner, quote_provider: QuoteProvider,
    clock_ns: Callable[[], int] = time.time_ns, recognize: Recognizer = screen.extract,
) -> tuple[dict[str, Any], str]:
    """Process one signed attachment in arrival order; never retry a stale CAS head.

    OCR and quote adapters have no order capability. The quote provider receives
    only the resolved contract, source digest and frozen policy digest, never
    free-form OCR instructions. Keep provider/signer RPC deadlines bounded in
    deployment; a transport failure is not silently treated as a fill.
    """
    digest(expected_head)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        _, _, registry = _scan(db, expected_head)
    policy = registry.screenshot_policy
    campaign = registry.screenshot_shadow_policy
    if policy is None or campaign is None:
        raise ValueError("worker requires a precommitted screenshot shadow campaign")
    started = integer(clock_ns(), registry.last_clock, MAX_NS)
    if started >= min(policy["expires_ns"], campaign["expires_ns"]):
        raise ValueError("worker campaign expired")
    policy_pin = stable_hash(policy)
    source = screen._signed(source_envelope, policy["source_key"], "SOURCE")
    _fields(source, {"policy_sha256", "guild_id", "channel_id", "author_id", "message_id",
                     "attachment_id", "image_sha256", "source_ns", "received_ns", "data_class"})
    if (source["policy_sha256"], source["guild_id"], source["channel_id"], source["data_class"]) != (
            policy_pin, GUILD_ID, CHANNELS["options-king"], policy["data_class"]):
        raise ValueError("worker source scope")
    if screen._id(source["author_id"]) not in policy["authors"]:
        raise ValueError("worker author not trusted")
    for field in ("message_id", "attachment_id"):
        screen._id(source[field])
    sent = integer(source["source_ns"], max(policy["frozen_ns"], campaign["frozen_ns"]), started)
    integer(source["received_ns"], sent, started)
    if started-sent >= policy["max_source_age_ns"]:
        raise ValueError("worker source already stale")
    image_pin = digest(source["image_sha256"])
    if (image_pin in registry.screenshot_images
            or source["message_id"] in registry.screenshot_messages
            or image_pin in integrity.blocked(registry)):
        raise ValueError("worker source replay or quarantine")
    width, height = screen.png_dimensions(image)
    if hashlib.sha256(image).hexdigest() != image_pin:
        raise ValueError("worker image pin mismatch")
    receipt = recognize(image)
    _fields(receipt, {"image_sha256", "engine_sha256", "width", "height", "passes"})
    if (receipt["image_sha256"], receipt["engine_sha256"], receipt["width"], receipt["height"]) != (
            image_pin, policy["ocr_engine_sha256"], width, height):
        raise ValueError("worker recognition binding")
    source_pin = stable_hash(source)
    completed = integer(clock_ns(), started, MAX_NS)
    payload = {**receipt, "source_sha256": source_pin, "completed_ns": completed}
    signature = sign_ocr(payload)
    after_sign = integer(clock_ns(), completed, MAX_NS)
    evidence = {"schema": screen.ENTRY, "authority": "RESEARCH_ONLY",
                "policy_sha256": policy_pin, "source": source_envelope,
                "recognition": {"payload": payload, "signature": signature},
                "quote": None, "as_of_ns": after_sign}
    preview = screen.evaluate(policy, evidence)
    if preview["reasons"] == ["NO_INDEPENDENT_QUOTE"] and preview["contract_key"] is not None:
        evidence["quote"] = quote_provider(preview["contract_key"], source_pin, policy_pin)
    final_clock = integer(clock_ns(), after_sign, MAX_NS)
    evidence["as_of_ns"] = final_clock
    # Final admission recomputes all timestamps, signatures and budget under a
    # CAS transaction. If another process changed the head, no entry is booked.
    return run(path, expected_head, {"schema": shadow.AUTO, "authority": "RESEARCH_ONLY",
                                    "campaign_sha256": stable_hash(campaign), "evidence": evidence},
               as_of_ns=final_clock)
