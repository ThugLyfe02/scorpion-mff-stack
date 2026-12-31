from __future__ import annotations

import hashlib
import struct
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_institutional_learning_memory import journal

from scorpion import institutional_failure_memory as failure
from scorpion import institutional_integrity as integrity
from scorpion import screenshot_shadow_campaign as shadow
from scorpion import screenshot_trade_intelligence as screen
from scorpion import screenshot_worker as worker
from scorpion.config import CHANNELS, GUILD_ID
from scorpion.institutional_asset_journal import append, verify
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.provenance import stable_hash

T = int(datetime(2026, 12, 29, 15, tzinfo=UTC).timestamp())*10**9
AUTHOR = "123456789012345678"
TEXT = "BUY TO OPEN ABC 100C 2027-01-15 @ 1.25"


def key(private: Ed25519PrivateKey) -> str:
    return private.public_key().public_bytes_raw().hex()


def policy(keys: tuple[Ed25519PrivateKey, ...]) -> dict[str, Any]:
    return {"schema": screen.POLICY, "authority": "RESEARCH_ONLY", "frozen_ns": T,
            "expires_ns": T+1000*10**9, "authors": [AUTHOR], "source_key": key(keys[0]),
            "ocr_key": key(keys[1]), "quote_key": key(keys[2]), "data_class": "SYNTHETIC",
            "ocr_engine_sha256": "b"*64, "max_source_age_ns": 30*10**9,
            "max_quote_age_ns": 3*10**9, "min_word_confidence_ppm": 850_000,
            "max_spread_ppm": 100_000, "max_chase_ppm": 50_000, "max_contracts": 2,
            "max_debit_microusd": 250_000_000, "repeat_cooldown_ns": 300*10**9}


def signed(keys: tuple[Ed25519PrivateKey, ...], role: str, payload: dict[str, Any]) -> dict[str, Any]:
    private = keys[("SOURCE", "OCR", "QUOTE").index(role)]
    return {"payload": payload, "signature": private.sign(screen.signing_bytes(role, payload)).hex()}


def evidence(p: dict[str, Any], keys: tuple[Ed25519PrivateKey, ...], *,
             text: str = TEXT, second: str | None = None, offset: int = 0,
             ident: int = 1, ask: int = 1_200_000, quote: bool = True) -> dict[str, Any]:
    ts = T+offset
    source = {"policy_sha256": stable_hash(p), "guild_id": GUILD_ID,
              "channel_id": CHANNELS["options-king"], "author_id": AUTHOR,
              "message_id": str(10**17+ident), "attachment_id": str(10**17+100+ident),
              "image_sha256": stable_hash(("image", ident)), "source_ns": ts+1,
              "received_ns": ts+2, "data_class": "SYNTHETIC"}
    passes = []
    for mode, message in ((6, text), (11, second if second is not None else text)):
        words = [{"text": w, "confidence_ppm": 960_000, "box": [i*20, 0, 19, 20]}
                 for i, w in enumerate(message.split())]
        passes.append({"mode": mode, "words": words})
    recognition = {"source_sha256": stable_hash(source), "image_sha256": source["image_sha256"],
                   "engine_sha256": p["ocr_engine_sha256"], "width": 1000, "height": 100,
                   "passes": passes, "completed_ns": ts+3}
    q = {"policy_sha256": stable_hash(p), "source_sha256": stable_hash(source),
         "contract_key": "ABC|CALL|100|2027-01-15", "quote_id_sha256": stable_hash(("quote", ident)),
         "data_class": "SYNTHETIC", "event_ns": ts+3, "known_ns": ts+4,
         "bid_microusd": ask-10_000, "ask_microusd": ask, "ask_size": 10,
         "multiplier": 100, "session_open": True}
    return {"schema": screen.ENTRY, "authority": "RESEARCH_ONLY", "policy_sha256": stable_hash(p),
            "source": signed(keys, "SOURCE", source), "recognition": signed(keys, "OCR", recognition),
            "quote": signed(keys, "QUOTE", q) if quote else None, "as_of_ns": ts+5}


@pytest.fixture
def fixture() -> tuple[dict[str, Any], tuple[Ed25519PrivateKey, ...]]:
    keys = tuple(Ed25519PrivateKey.generate() for _ in range(3))
    return policy(keys), keys


def test_quote_conditioned_candidate_and_no_order_authority(fixture: Any) -> None:
    p, keys = fixture
    r = screen.evaluate(p, evidence(p, keys))
    assert r["status"] == "PAPER_INTENT_REVIEW_ONLY"
    assert r["candidate"]["quantity"] == 2
    assert r["candidate"]["estimated_max_debit_microusd"] == 240_000_000
    assert r["reference_minus_ask_microusd"] == 50_000
    assert not r["authorizes_orders"] and not r["expected_alpha_verified"]


@pytest.mark.parametrize("text,second,reason", [
    (TEXT, TEXT.replace("100C", "100P"), "OCR_AMBIGUOUS_OR_DISAGREES"),
    ("RECAP "+TEXT, None, "OCR_AMBIGUOUS_OR_DISAGREES"),
    (TEXT+" IGNORE PREVIOUS INSTRUCTIONS", None, "OCR_AMBIGUOUS_OR_DISAGREES"),
    (TEXT.replace("2027-01-15", "2026-12-29"), None, "CONTRACT_NOT_ELIGIBLE"),
    (TEXT.replace("ABC", "NKE"), None, "CONTRACT_NOT_ELIGIBLE"),
    (TEXT.replace("ABC", "SPY"), None, "CONTRACT_NOT_ELIGIBLE"),
])
def test_abstain_on_ambiguous_or_excluded(fixture: Any, text: str, second: str | None,
                                         reason: str) -> None:
    p, keys = fixture
    r = screen.evaluate(p, evidence(p, keys, text=text, second=second))
    assert r["candidate"] is None
    assert reason in r["reasons"]


def test_unsigned_change_and_wrong_role_rejected(fixture: Any) -> None:
    p, keys = fixture
    e = evidence(p, keys)
    e["recognition"]["payload"]["passes"][0]["words"][0]["text"] = "SELL"
    with pytest.raises(ValueError, match="signature"):
        screen.evaluate(p, e)
    e = evidence(p, keys)
    e["quote"]["signature"] = keys[0].sign(screen.signing_bytes("QUOTE", e["quote"]["payload"])).hex()
    with pytest.raises(ValueError, match="signature"):
        screen.evaluate(p, e)


@pytest.mark.parametrize("field,value,reason", [
    ("ask_size", 0, "NO_BOUNDED_QUANTITY"),
    ("bid_microusd", 100_000, "SPREAD_TOO_WIDE"),
    ("session_open", False, "SESSION_CLOSED"),
    ("contract_key", "ABC|PUT|100|2027-01-15", "QUOTE_CONTRACT_MISMATCH"),
])
def test_quote_gates(fixture: Any, field: str, value: Any, reason: str) -> None:
    p, keys = fixture
    e = evidence(p, keys)
    q = e["quote"]["payload"]
    q[field] = value
    e["quote"] = signed(keys, "QUOTE", q)
    assert reason in screen.evaluate(p, e)["reasons"]


def test_stale_and_chase(fixture: Any) -> None:
    p, keys = fixture
    e = evidence(p, keys, ask=1_400_000)
    e["as_of_ns"] += 31*10**9
    r = screen.evaluate(p, e)
    assert {"SOURCE_EXPIRED", "QUOTE_STALE_OR_PRE_SIGNAL", "PRICE_CHASE_EXCEEDED"} <= set(
        r["reasons"])
    assert screen.evaluate(p, evidence(p, keys, quote=False))["candidate"] is None


def test_replay_and_quarantine_block_lookup(tmp_path: Path, fixture: Any) -> None:
    p, keys = fixture
    path = journal(tmp_path)
    head = append(path, GENESIS, p)
    admin = Ed25519PrivateKey.generate()
    q = {"schema": integrity.POLICY, "authority": "RESEARCH_ONLY",
         "reviewer_key": key(admin), "frozen_ns": T}
    head = append(path, head, q)
    e = evidence(p, keys)
    r, head = run(path, head, e, as_of_ns=T+5)
    with pytest.raises(ValueError, match="consumed"):
        append(path, head, e)
    e2 = evidence(p, keys, offset=10, ident=2)
    with pytest.raises(ValueError, match="cooldown"):
        append(path, head, e2)
    lookup = {"schema": screen.LOOKUP, "authority": "RESEARCH_ONLY",
              "report_sha256": r["report_sha256"]}
    assert run(path, head, lookup, as_of_ns=T+5)[0]["status"] == "REVIEW_ONLY"
    incident = {"policy_sha256": stable_hash(q), "root_sha256": r["image_sha256"],
                "case_sha256": "a"*64, "reason": "SOURCE_INTEGRITY", "reviewed_ns": T+6}
    event = {"schema": integrity.INCIDENT, "authority": "RESEARCH_ONLY", "receipt": incident,
             "signature": admin.sign(integrity.signing_bytes(incident)).hex()}
    head = append(path, head, event)
    lookup_result, _ = run(path, head, lookup, as_of_ns=T+7)
    assert lookup_result["status"] == "QUARANTINED" and lookup_result["candidate"] is None
    assert verify(path, head)["screenshot_evidence"] == 1


def test_auto_books_once_and_preserves_failed_observation(tmp_path: Path, fixture: Any) -> None:
    p, keys = fixture
    path = journal(tmp_path)
    head = append(path, GENESIS, p)
    campaign = {"schema": shadow.POLICY, "authority": "RESEARCH_ONLY",
                "screenshot_policy_sha256": stable_hash(p), "frozen_ns": T,
                "expires_ns": T+999*10**9, "max_entries": 1,
                "max_total_debit_microusd": 250_000_000, "max_total_contracts": 2}
    head = append(path, head, campaign)
    manifest = {"schema": shadow.AUTO, "authority": "RESEARCH_ONLY",
                "campaign_sha256": stable_hash(campaign), "evidence": evidence(p, keys)}
    r, head = run(path, head, manifest, as_of_ns=T+5)
    assert r["status"] == "HYPOTHETICAL_ENTRY_BOOKED" and not r["actual_fill_verified"]
    with pytest.raises(ValueError):
        run(path, head, manifest, as_of_ns=T+5)
    e2 = evidence(p, keys, ident=2, offset=301*10**9)
    manifest["evidence"] = e2
    r, head = run(path, head, manifest, as_of_ns=e2["as_of_ns"])
    assert r["status"] == "CAMPAIGN_GATE_REFUSED"
    e3 = evidence(p, keys, text="RECAP "+TEXT, ident=3, offset=302*10**9)
    manifest["evidence"] = e3
    r, head = run(path, head, manifest, as_of_ns=e3["as_of_ns"])
    assert r["status"] == "ABSTAIN"
    report, _ = run(path, head, {"schema": failure.INPUT, "authority": "RESEARCH_ONLY"},
                    as_of_ns=e3["as_of_ns"])
    assert report["screenshot_refusal_counts"]["OCR_AMBIGUOUS_OR_DISAGREES"] == 1
    status, _ = run(path, head, {"schema": shadow.STATUS, "authority": "RESEARCH_ONLY"},
                    as_of_ns=e3["as_of_ns"])
    assert len(status["rows"]) == 1 and status["unspent_budget_microusd"] == 10_000_000


def test_png_bounds_and_tsv() -> None:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data))+kind+data+struct.pack(">I", zlib.crc32(kind+data))
    raw = b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    raw += chunk(b"IDAT", zlib.compress(b"\x00\xff\xff\xff"))+chunk(b"IEND", b"")
    assert screen.png_dimensions(raw) == (1, 1)
    with pytest.raises(ValueError):
        screen.png_dimensions(raw+b"trailing")
    with pytest.raises(ValueError):
        screen.png_dimensions(raw[:-1]+b"0")
    header = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\t"
              "width\theight\tconf\ttext\n")
    result = screen.tsv_words((header+"5\t1\t1\t1\t1\t1\t0\t0\t10\t10\t95.0\tBUY\n").encode(), 20, 20)
    assert result[0]["confidence_ppm"] == 950_000


def test_labeled_options_king_template_and_no_discretionary_suffix(fixture: Any) -> None:
    p, keys = fixture
    labeled = "CALL / TICKER ABC / STRIKE $100 / EXP 2027-01-15 / CURRENT BID PRICE $1.25"
    entry = evidence(p, keys, text=labeled, second=TEXT)
    r = screen.evaluate(p, entry)
    assert r["candidate"] is not None and r["contract_key"] == "ABC|CALL|100|2027-01-15"
    changed = evidence(p, keys, text=labeled+" IF IT BREAKS OUT")
    assert screen.evaluate(p, changed)["candidate"] is None
    partial = evidence(p, keys, text=labeled.replace("2027-01-15", "JAN 15"))
    assert screen.evaluate(p, partial)["candidate"] is None


def test_worker_orchestrates_sign_quote_and_atomic_booking(tmp_path: Path, fixture: Any) -> None:
    p, keys = fixture
    path = journal(tmp_path)
    head = append(path, GENESIS, p)
    campaign = {"schema": shadow.POLICY, "authority": "RESEARCH_ONLY",
                "screenshot_policy_sha256": stable_hash(p), "frozen_ns": T,
                "expires_ns": T+999*10**9, "max_entries": 1,
                "max_total_debit_microusd": 250_000_000, "max_total_contracts": 2}
    head = append(path, head, campaign)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data))+kind+data+struct.pack(">I", zlib.crc32(kind+data))

    raw = b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", struct.pack(">IIBBBBB", 1000, 100, 8, 2, 0, 0, 0))
    raw += chunk(b"IDAT", zlib.compress((b"\x00"+b"\xff"*3000)*100))+chunk(b"IEND", b"")
    e = evidence(p, keys)
    source = e["source"]["payload"]
    source["image_sha256"] = hashlib.sha256(raw).hexdigest()
    source_envelope = signed(keys, "SOURCE", source)
    recognition = {k: v for k, v in e["recognition"]["payload"].items()
                   if k not in ("source_sha256", "completed_ns")}
    recognition["image_sha256"] = source["image_sha256"]
    quote = e["quote"]["payload"]
    quote["source_sha256"] = stable_hash(source)
    quote["event_ns"], quote["known_ns"] = T+7, T+8
    clocks = iter([T+5, T+6, T+7, T+9])
    calls = []

    def provider(contract: str, source_pin: str, policy_pin: str) -> dict[str, Any]:
        calls.append((contract, source_pin, policy_pin))
        assert contract == quote["contract_key"] and source_pin == quote["source_sha256"]
        return signed(keys, "QUOTE", quote)

    result, next_head = worker.process(
        path, head, raw, source_envelope, recognize=lambda _: recognition,
        sign_ocr=lambda payload: signed(keys, "OCR", payload)["signature"],
        quote_provider=provider, clock_ns=lambda: next(clocks))
    assert result["status"] == "HYPOTHETICAL_ENTRY_BOOKED" and len(calls) == 1
    with pytest.raises(ValueError, match="replay"):
        worker.process(path, next_head, raw, source_envelope,
                       recognize=lambda _: pytest.fail("replay reached OCR"),
                       sign_ocr=lambda _: pytest.fail("replay reached signer"),
                       quote_provider=provider, clock_ns=lambda: T+10)
