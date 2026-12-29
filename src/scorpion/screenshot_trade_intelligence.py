"""Bounded local OCR and signed screenshot-to-paper-intent research.

Pixels and OCR text are untrusted input, not instructions or order authority.
Only explicit, single-contract, long-option entry callouts are recognized.
"""
from __future__ import annotations

import hashlib
import re
import struct
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .config import CHANNELS, EXCLUDED_TICKERS, GUILD_ID, MARKET_TZ
from .domain import EventKind, RawDiscordMessage
from .eligibility import classify_eligibility
from .execution_meta_labels import _fields, _hex
from .institutional_filings import MAX_NS
from .market_intelligence_assets import digest, integer
from .parser import parse_message_with_evidence
from .provenance import canonical_json, stable_hash

POLICY = "scorpion.screenshot-policy.v1"
ENTRY = "scorpion.screenshot-evidence.v1"
REPORT = "scorpion.screenshot-evidence-report.v1"
LOOKUP = "scorpion.screenshot-lookup-input.v1"
SCALE = 1_000_000
MAX_IMAGE = 8 << 20
MAX_PIXELS = 4_000_000
MAX_TSV = 256 << 10
OCR_ENGINE = Path("/usr/bin/tesseract")
OCR_MODES = (6, 11)
CALL = re.compile(
    r"BUY TO OPEN (?P<ticker>[A-Z]{1,6}) (?P<strike>[0-9]{1,5}(?:\.[0-9]{1,3})?)"
    r"(?P<right>C|P) (?P<expiry>20[0-9]{2}-[0-9]{2}-[0-9]{2}) @ "
    r"\$?(?P<premium>[0-9]{1,5}(?:\.[0-9]{1,4})?)"
)
# Existing Options King text templates, but deliberately no inferred date, premium,
# or discretionary suffix. Exact labels and separators are the only flexibility.
TEMPLATE = re.compile(
    r"(?P<right>CALL|PUT)\s*/?\s*TICKER\s*[:/]?\s*\$?(?P<ticker>[A-Z]{1,6})"
    r"\s*/?\s*STRIKE\s*[:/]?\s*\$?(?P<strike>[0-9]{1,5}(?:\.[0-9]{1,3})?)"
    r"\s*/?\s*EXP(?:IRY)?\s*[:/]?\s*(?P<expiry>20[0-9]{2}-[0-9]{2}-[0-9]{2})"
    r"\s*/?\s*(?:CURRENT BID PRICE|PREMIUM PRICE)\s*[:/]?\s*"
    r"\$?(?P<premium>(?:[0-9]{1,5}(?:\.[0-9]{1,4})?|\.[0-9]{1,4}))"
)
SNOWFLAKE = re.compile(r"[0-9]{16,22}")


def signing_bytes(role: str, payload: dict[str, Any]) -> bytes:
    if role not in ("SOURCE", "OCR", "QUOTE"):
        raise ValueError("screenshot signature role")
    return b"scorpion.screenshot.v1\0"+role.encode()+b"\0"+canonical_json(payload).encode()


def _signed(envelope: dict[str, Any], key: str, role: str) -> dict[str, Any]:
    _fields(envelope, {"payload", "signature"})
    payload = envelope["payload"]
    if not isinstance(payload, dict):
        raise ValueError("screenshot signed payload")
    try:
        Ed25519PublicKey.from_public_bytes(_hex(key, 32)).verify(
            _hex(envelope["signature"], 64), signing_bytes(role, payload))
    except InvalidSignature as exc:
        raise ValueError("screenshot signature") from exc
    return payload


def _id(value: Any) -> str:
    if not isinstance(value, str) or not SNOWFLAKE.fullmatch(value):
        raise ValueError("Discord source identity")
    return value


def validate_policy(policy: dict[str, Any]) -> int:
    _fields(policy, {"schema", "authority", "frozen_ns", "expires_ns", "authors",
                     "source_key", "ocr_key", "quote_key", "data_class", "ocr_engine_sha256",
                     "max_source_age_ns", "max_quote_age_ns", "min_word_confidence_ppm",
                     "max_spread_ppm", "max_chase_ppm", "max_contracts", "max_debit_microusd",
                     "repeat_cooldown_ns"})
    if (policy["schema"], policy["authority"]) != (POLICY, "RESEARCH_ONLY"):
        raise ValueError("screenshot policy scope")
    if policy["data_class"] not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER"):
        raise ValueError("screenshot evidence class")
    keys = [_hex(policy[k], 32) for k in ("source_key", "ocr_key", "quote_key")]
    if len(set(keys)) != 3:
        raise ValueError("distinct screenshot signers required")
    digest(policy["ocr_engine_sha256"])
    authors = policy["authors"]
    if not isinstance(authors, list) or not 1 <= len(authors) <= 64:
        raise ValueError("screenshot author roster")
    if [_id(v) for v in authors] != sorted(set(authors)):
        raise ValueError("screenshot author roster order")
    frozen = integer(policy["frozen_ns"], 1, MAX_NS)
    integer(policy["expires_ns"], frozen+1, MAX_NS)
    integer(policy["max_source_age_ns"], 1, 300*10**9)
    integer(policy["max_quote_age_ns"], 1, 3*10**9)
    integer(policy["min_word_confidence_ppm"], 850_000, SCALE)
    integer(policy["max_spread_ppm"], 1, 200_000)
    integer(policy["max_chase_ppm"], 0, 100_000)
    integer(policy["max_contracts"], 1, 100)
    integer(policy["max_debit_microusd"], 1, 10**12)
    integer(policy["repeat_cooldown_ns"], 300*10**9, 86400*10**9)
    return frozen


def png_dimensions(raw: bytes) -> tuple[int, int]:
    """Bound decoder work before invoking the local OCR engine."""
    if (not 33 <= len(raw) <= MAX_IMAGE or raw[:8] != b"\x89PNG\r\n\x1a\n"
            or raw[8:16] != b"\x00\x00\x00\x0dIHDR"):
        raise ValueError("bounded PNG required")
    width, height, depth, color, compression, filtering, interlace = struct.unpack(
        ">IIBBBBB", raw[16:29])
    if (not 1 <= width <= 4096 or not 1 <= height <= 4096 or width*height > MAX_PIXELS
            or depth != 8 or color not in (0, 2, 6)
            or compression != 0 or filtering != 0 or interlace != 0):
        raise ValueError("unsupported PNG geometry or encoding")
    # Enforce a single static image and no trailing concatenated payload.
    offset = 8
    first = True
    count = 0
    import zlib

    while offset+12 <= len(raw):
        size = int.from_bytes(raw[offset:offset+4], "big")
        kind = raw[offset+4:offset+8]
        end = offset+12+size
        count += 1
        if end > len(raw) or count > 4096 or (kind == b"IHDR") != first:
            raise ValueError("invalid PNG chunk boundary")
        if kind not in (b"IHDR", b"IDAT", b"IEND", b"pHYs", b"sRGB", b"gAMA", b"cHRM", b"tRNS"):
            raise ValueError("unsupported PNG chunk")
        if zlib.crc32(raw[offset+4:end-4]) != int.from_bytes(raw[end-4:end], "big"):
            raise ValueError("PNG checksum mismatch")
        if kind == b"IEND":
            if size or end != len(raw):
                raise ValueError("PNG trailing content")
            return width, height
        first = False
        offset = end
    raise ValueError("PNG end missing")


def tsv_words(raw: bytes, width: int, height: int) -> list[dict[str, Any]]:
    if not 0 < len(raw) <= MAX_TSV:
        raise ValueError("OCR output bound")
    lines = raw.decode("utf-8", errors="strict").splitlines()
    if not lines or lines[0] != (
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\t"
            "width\theight\tconf\ttext"):
        raise ValueError("OCR TSV schema")
    words = []
    for line in lines[1:]:
        fields = line.split("\t")
        if len(fields) != 12:
            raise ValueError("OCR TSV columns")
        if fields[0] != "5":
            continue
        if not fields[11].strip():
            continue
        try:
            conf = Decimal(fields[10])
            x, y, w, h = map(int, fields[6:10])
            if not conf.is_finite():
                raise ValueError("OCR confidence")
            score = int(conf*10_000)
        except (InvalidOperation, ValueError, OverflowError) as exc:
            raise ValueError("OCR word evidence") from exc
        words.append({"text": fields[11], "confidence_ppm": score,
                      "box": [x, y, w, h]})
    _validate_words(words, width, height)
    return words


def _validate_words(words: Any, width: int, height: int) -> None:
    if not isinstance(words, list) or len(words) > 256:
        raise ValueError("OCR words bound")
    for row in words:
        _fields(row, {"text", "confidence_ppm", "box"})
        word = row["text"]
        if (not isinstance(word, str) or not 1 <= len(word) <= 80
                or not word.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in word)):
            raise ValueError("OCR unsupported text")
        integer(row["confidence_ppm"], 0, SCALE)
        box = row["box"]
        if not isinstance(box, list) or len(box) != 4:
            raise ValueError("OCR word box")
        x, y = integer(box[0], 0, width-1), integer(box[1], 0, height-1)
        integer(box[2], 1, width-x)
        integer(box[3], 1, height-y)


def extract(raw: bytes, *, timeout_seconds: int = 4) -> dict[str, Any]:
    """Run two layouts concurrently, offline. The output requires a worker signature."""
    width, height = png_dimensions(raw)
    integer(timeout_seconds, 1, 10)
    engine_pin = hashlib.sha256(OCR_ENGINE.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="scorpion-ocr-") as directory:
        image = Path(directory)/"input.png"
        image.write_bytes(raw)

        def process(mode: int) -> dict[str, Any]:
            out = Path(directory)/f"ocr-{mode}.tsv"
            with out.open("wb") as handle:
                subprocess.run([str(OCR_ENGINE), str(image), "stdout", "-l", "eng",
                                "--psm", str(mode), "tsv"], stdin=subprocess.DEVNULL,
                               stdout=handle, stderr=subprocess.DEVNULL, check=True,
                               timeout=timeout_seconds,
                               env={"PATH": "/usr/bin:/bin", "OMP_THREAD_LIMIT": "1",
                                    "LC_ALL": "C.UTF-8"})
            with out.open("rb") as handle:
                return {"mode": mode, "words": tsv_words(handle.read(MAX_TSV+1), width, height)}

        with ThreadPoolExecutor(max_workers=2) as pool:
            passes = list(pool.map(process, OCR_MODES))
    return {"image_sha256": hashlib.sha256(raw).hexdigest(), "engine_sha256": engine_pin,
            "width": width, "height": height, "passes": passes}


def _parse(words: list[dict[str, Any]], *, minimum: int) -> re.Match[str] | None:
    if not words or any(w["confidence_ppm"] < minimum for w in words):
        return None
    # Never repair a ticker, decimal point, expiration, or C/P character.
    text = " ".join(w["text"] for w in words).upper()
    direct = CALL.fullmatch(text)
    if direct is not None:
        return direct
    template = TEMPLATE.fullmatch(text)
    if template is None:
        return None
    # Canonicalize known syntax, not characters or numeric values inferred from pixels.
    fields = template.groupdict()
    right = "C" if fields["right"] == "CALL" else "P"
    premium = fields["premium"]
    if premium.startswith("."):
        premium = "0"+premium
    canonical = (f"BUY TO OPEN {fields['ticker']} {fields['strike']}{right} "
                 f"{fields['expiry']} @ {premium}")
    return CALL.fullmatch(canonical)


def _timestamp(ns: int) -> datetime:
    return datetime.fromtimestamp(ns//10**9, UTC)


def evaluate(policy: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    validate_policy(policy)
    _fields(entry, {"schema", "authority", "policy_sha256", "source", "recognition",
                    "quote", "as_of_ns"})
    if (entry["schema"], entry["authority"], entry["policy_sha256"]) != (
            ENTRY, "RESEARCH_ONLY", stable_hash(policy)):
        raise ValueError("screenshot evidence binding")
    clock = integer(entry["as_of_ns"], policy["frozen_ns"], MAX_NS)
    source = _signed(entry["source"], policy["source_key"], "SOURCE")
    _fields(source, {"policy_sha256", "guild_id", "channel_id", "author_id", "message_id",
                     "attachment_id", "image_sha256", "source_ns", "received_ns", "data_class"})
    if (source["policy_sha256"], source["guild_id"], source["channel_id"], source["data_class"]) != (
            entry["policy_sha256"], GUILD_ID, CHANNELS["options-king"], policy["data_class"]):
        raise ValueError("screenshot source scope")
    if _id(source["author_id"]) not in policy["authors"]:
        raise ValueError("untrusted screenshot author")
    for k in ("message_id", "attachment_id"):
        _id(source[k])
    image_sha = digest(source["image_sha256"])
    sent = integer(source["source_ns"], policy["frozen_ns"], clock)
    received = integer(source["received_ns"], sent, clock)
    recognition = _signed(entry["recognition"], policy["ocr_key"], "OCR")
    _fields(recognition, {"source_sha256", "image_sha256", "engine_sha256", "width", "height",
                          "passes", "completed_ns"})
    if (recognition["source_sha256"], recognition["image_sha256"], recognition["engine_sha256"]) != (
            stable_hash(source), image_sha, policy["ocr_engine_sha256"]):
        raise ValueError("OCR source or engine binding")
    completed = integer(recognition["completed_ns"], received, clock)
    width = integer(recognition["width"], 1, 4096)
    height = integer(recognition["height"], 1, 4096)
    if width*height > MAX_PIXELS:
        raise ValueError("OCR pixel bound")
    passes = recognition["passes"]
    if not isinstance(passes, list) or len(passes) != 2:
        raise ValueError("OCR layout roster")
    matches = []
    for mode, row in zip(OCR_MODES, passes, strict=True):
        _fields(row, {"mode", "words"})
        if row["mode"] != mode:
            raise ValueError("OCR mode mismatch")
        _validate_words(row["words"], width, height)
        matches.append(_parse(row["words"], minimum=policy["min_word_confidence_ppm"]))
    flags: list[str] = []
    if clock >= policy["expires_ns"] or clock-sent >= policy["max_source_age_ns"]:
        flags.append("SOURCE_EXPIRED")
    candidate = None
    contract = None
    quote_pin = None
    reference = None
    price_improvement = None
    first, second = matches
    if first is None or second is None or first.groupdict() != second.groupdict():
        flags.append("OCR_AMBIGUOUS_OR_DISAGREES")
    else:
        text = first.group(0)
        try:
            event = parse_message_with_evidence(RawDiscordMessage(
                source["message_id"], source["guild_id"], source["channel_id"], source["author_id"],
                text, _timestamp(sent), _timestamp(received)), frozenset(policy["authors"])).event
            if (event.kind != EventKind.ENTRY or event.contract_key is None
                    or event.ticker in EXCLUDED_TICKERS or not classify_eligibility(event).allowed
                    or event.expiry is None
                    or event.expiry <= _timestamp(clock).astimezone(MARKET_TZ).date()
                    or event.strike is None or event.strike <= 0 or event.referenced_price is None
                    or event.referenced_price <= 0):
                flags.append("CONTRACT_NOT_ELIGIBLE")
            else:
                contract = event.contract_key
                reference = int(event.referenced_price*SCALE)
        except (ValueError, OverflowError):
            flags.append("INVALID_CONTRACT")
    quote = entry["quote"]
    if quote is None:
        flags.append("NO_INDEPENDENT_QUOTE")
    else:
        q = _signed(quote, policy["quote_key"], "QUOTE")
        _fields(q, {"policy_sha256", "source_sha256", "contract_key", "quote_id_sha256",
                    "data_class", "event_ns", "known_ns", "bid_microusd", "ask_microusd",
                    "ask_size", "multiplier", "session_open"})
        if (q["policy_sha256"], q["source_sha256"], q["data_class"]) != (
                entry["policy_sha256"], stable_hash(source), policy["data_class"]):
            raise ValueError("quote binding")
        quote_pin = digest(q["quote_id_sha256"])
        event_ns = integer(q["event_ns"], 1, clock)
        known_ns = integer(q["known_ns"], event_ns, clock)
        bid = integer(q["bid_microusd"], 1, 10**12)
        ask = integer(q["ask_microusd"], bid, 10**12)
        size = integer(q["ask_size"], 0, 10**6)
        integer(q["multiplier"], 100, 100)
        if type(q["session_open"]) is not bool:
            raise ValueError("quote session declaration")
        if q["contract_key"] != contract or contract is None:
            flags.append("QUOTE_CONTRACT_MISMATCH")
        if event_ns < sent or clock-event_ns >= policy["max_quote_age_ns"]:
            flags.append("QUOTE_STALE_OR_PRE_SIGNAL")
        if not q["session_open"]:
            flags.append("SESSION_CLOSED")
        if (ask-bid)*2*SCALE > policy["max_spread_ppm"]*(ask+bid):
            flags.append("SPREAD_TOO_WIDE")
        if reference is not None:
            if ask*SCALE > reference*(SCALE+policy["max_chase_ppm"]):
                flags.append("PRICE_CHASE_EXCEEDED")
            price_improvement = reference-ask
        quantity = min(policy["max_contracts"], size,
                       policy["max_debit_microusd"]//(ask*100))
        if quantity <= 0:
            flags.append("NO_BOUNDED_QUANTITY")
        if not flags:
            candidate = {"contract_key": contract, "side": "BUY_TO_OPEN", "quantity": quantity,
                         "limit_microusd": ask, "estimated_max_debit_microusd": quantity*ask*100,
                         "quote_id_sha256": quote_pin,
                         "expires_ns": min(policy["expires_ns"], sent+policy["max_source_age_ns"],
                                           event_ns+policy["max_quote_age_ns"]),
                         "intent_id": stable_hash(("screenshot-paper-intent", stable_hash(source),
                                                   contract, quote_pin))}
        # A quote can precede OCR completion, but is only usable once both are known.
        integer(max(known_ns, completed), received, clock)
    result = {"schema": REPORT, "authority": "RESEARCH_ONLY", "policy_sha256": entry["policy_sha256"],
              "image_sha256": image_sha, "source_sha256": stable_hash(source),
              "recognition_sha256": stable_hash(recognition), "quote_id_sha256": quote_pin,
              "message_id": source["message_id"], "contract_key": contract,
              "as_of_ns": clock, "source_ns": sent, "reference_microusd": reference,
              "reference_minus_ask_microusd": price_improvement,
              "status": "PAPER_INTENT_REVIEW_ONLY" if candidate else "ABSTAIN",
              "reasons": sorted(set(flags)), "candidate": candidate,
              "actual_source_authenticated": False, "expected_alpha_verified": False,
              "authorizes_orders": False, "authorizes_live_trading": False,
              "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}


def main() -> int:
    """Produce a private, unsigned OCR receipt for the independent OCR worker to attest."""
    import argparse
    import time

    from .execution_meta_labels import _unique_json
    from .institutional_evidence_vault import _read
    from .paper_artifact_io import publish_private_artifact

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--image", type=Path, required=True)
    cli.add_argument("--source", type=Path, required=True, help="Private signed source envelope")
    cli.add_argument("--source-pin", required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    try:
        source_bytes = _read(args.source, 32 << 10, private=True)
        if hashlib.sha256(source_bytes).hexdigest() != digest(args.source_pin):
            raise ValueError("source file pin")
        source_envelope: dict[str, Any] = _unique_json(source_bytes)
        payload = source_envelope["payload"]
        raw = _read(args.image, MAX_IMAGE, private=True)
        if hashlib.sha256(raw).hexdigest() != digest(payload["image_sha256"]):
            raise ValueError("image source digest mismatch")
        receipt = extract(raw)
        receipt.update(source_sha256=stable_hash(payload), completed_ns=time.time_ns())
        pin = publish_private_artifact(args.out, canonical_json(receipt).encode(), limit=MAX_TSV*2)
        print(canonical_json({"status": "UNSIGNED_OCR_RECEIPT", "sha256": pin,
                              "authorizes_orders": False}))
        return 0
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError):
        print('{"status":"SCREENSHOT_OCR_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
