from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_institutional_learning_memory import journal
from test_screenshot_replay_and_broker_review import probe
from test_screenshot_trade_intelligence import T, evidence, policy, signed

from scorpion import screenshot_broker_review as broker
from scorpion.institutional_memory_cli import run
from scorpion.market_asset_memory import GENESIS
from scorpion.options_paper_ledger import Intent, OptionPaperLedger
from scorpion.provenance import stable_hash
from scorpion.screenshot_dispatch_gate import ScreenshotDispatchGate


def enrolled(tmp: Path) -> tuple[Any, ...]:
    path = journal(tmp)
    keys = tuple(Ed25519PrivateKey.generate() for _ in range(3))
    p = policy(keys)
    p["data_class"] = "DECLARED_EXTERNAL_PAPER"
    _, head = run(path, GENESIS, p, as_of_ns=T)
    e = evidence(p, keys)
    src = e["source"]["payload"]
    src["data_class"] = p["data_class"]
    e["source"] = signed(keys, "SOURCE", src)
    rec = e["recognition"]["payload"]
    rec["source_sha256"] = stable_hash(src)
    e["recognition"] = signed(keys, "OCR", rec)
    q = e["quote"]["payload"]
    q["source_sha256"] = stable_hash(src)
    q["data_class"] = p["data_class"]
    e["quote"] = signed(keys, "QUOTE", q)
    result, head = run(path, head, e, as_of_ns=e["as_of_ns"])
    ledger = OptionPaperLedger(tmp/"orders.db", "paper-test", 100_000)
    return path, keys, result, head, ledger, q


def reserve(path: Path, result: Any, head: str, ledger: OptionPaperLedger) -> Any:
    return broker.prepare_review(
        path, head, result["report_sha256"], probe=probe(), pinned_account="paper-test",
        max_fee_cents_per_contract=100, clock_ns=lambda: T+10, ledger=ledger,
    )


def fresh(q: Any, keys: Any, **changes: Any) -> Any:
    payload = {**q, "quote_id_sha256": "d"*64, "event_ns": T+20, "known_ns": T+21,
               **changes}
    return signed(keys, "QUOTE", payload)


def test_atomic_reservation_and_claim_proof(tmp_path: Path) -> None:
    path, keys, result, head, ledger, q = enrolled(tmp_path)
    r = reserve(path, result, head, ledger)
    client = r["client_id"]
    assert ledger.summary()["reserved_cents"] == 24_200
    with pytest.raises(ValueError):
        reserve(path, result, head, ledger)
    ledger.review(client, "operator")
    rows, book = ledger.execution_view()
    with pytest.raises(ValueError, match="proof required"):
        ledger.claim_dispatch(client, "SUBMIT", book, "a"*64)
    gate = ScreenshotDispatchGate(path, lambda: fresh(q, keys), clock_ns=lambda: T+22)
    with gate.prove(rows[0]) as proof:
        ledger.claim_dispatch(client, "SUBMIT", book, "a"*64,
                              screenshot_quote_sha256=proof.quote_sha256,
                              screenshot_quote_receipt=proof.receipt.journal_record())
    assert ledger.summary()["unknown"] == 1


def test_cross_source_duplicate_rolls_back(tmp_path: Path) -> None:
    path, _, result, head, ledger, _ = enrolled(tmp_path)
    call = "entry-"+result["message_id"]
    ledger.register_call(call, "ABC270115C00100000", 10_000_000)
    ledger.prepare(Intent(call, "existing-text-event", "ENTRY", 1, 120, 100))
    with pytest.raises(ValueError, match="stage already used"):
        reserve(path, result, head, ledger)
    rows, _ = ledger.execution_view()
    assert len(rows) == 1 and "screenshot_binding" not in rows[0]


@pytest.mark.parametrize("changes,clock", [
    ({"ask_microusd": 1_210_000}, T+22),
    ({"ask_size": 1}, T+22),
    ({"contract_key": "XYZ|CALL|100|2027-01-15"}, T+22),
    ({"session_open": False}, T+22),
    ({}, T+4*10**9),
    ({"known_ns": T+30}, T+22),
])
def test_final_gate_refuses_bad_quotes(tmp_path: Path, changes: Any, clock: int) -> None:
    path, keys, result, head, ledger, q = enrolled(tmp_path)
    reserve(path, result, head, ledger)
    rows, _ = ledger.execution_view()
    gate = ScreenshotDispatchGate(
        path, lambda: fresh(q, keys, **changes), clock_ns=lambda: clock,
    )
    with pytest.raises(ValueError), gate.prove(rows[0]):
        pytest.fail("invalid proof admitted")
    assert ledger.summary()["unknown"] == 0


def test_journal_head_change_refuses_dispatch(tmp_path: Path) -> None:
    from test_screenshot_trade_intelligence import key

    from scorpion import institutional_integrity as integrity
    from scorpion.institutional_asset_journal import append

    path, keys, result, head, ledger, q = enrolled(tmp_path)
    reserve(path, result, head, ledger)
    rows, _ = ledger.execution_view()
    append(path, head, {"schema": integrity.POLICY, "authority": "RESEARCH_ONLY",
                        "reviewer_key": key(Ed25519PrivateKey.generate()), "frozen_ns": T+12})
    gate = ScreenshotDispatchGate(path, lambda: fresh(q, keys), clock_ns=lambda: T+22)
    with pytest.raises(ValueError, match="expected head mismatch"), gate.prove(rows[0]):
        pytest.fail("obsolete head admitted")


def test_real_dispatch_path_with_mock_transport(tmp_path: Path, monkeypatch: Any) -> None:
    import json
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta
    from decimal import Decimal

    from scorpion.fail_safe_control import NoTradeSafetyLatch
    from scorpion.options_paper_execution import (
        OPTIONS_EXECUTION_COMPONENT,
        DispatchPermit,
        OptionsPaperExecution,
    )
    from scorpion.options_paper_probe import ORIGIN, PaperProbeError
    from scorpion.provenance import canonical_json

    path, keys, result, head, ledger, q = enrolled(tmp_path)
    r = reserve(path, result, head, ledger)
    client = r["client_id"]
    ledger.review(client, "operator")
    latch = NoTradeSafetyLatch(tmp_path/"latch.db")
    latch.clear_no_trade(OPTIONS_EXECUTION_COMPONENT, operator="fixture", reason="test")
    signing = Ed25519PrivateKey.generate()
    now = datetime.now(UTC)
    _, book = ledger.execution_view()
    permit = DispatchPermit("paper-test", client, "SUBMIT", book,
                            stable_hash(latch.state(OPTIONS_EXECUTION_COMPONENT)),
                            now, now+timedelta(seconds=20), b"")
    permit = replace(permit, signature=signing.sign(canonical_json(permit.payload()).encode()))
    monkeypatch.setenv("SCORPION_OPTIONS_ALPACA_PAPER_KEY", "fixture-key")
    monkeypatch.setenv("SCORPION_OPTIONS_ALPACA_PAPER_SECRET", "fixture-secret")
    sent = []

    def transport(request: Any, timeout: float) -> tuple[int, bytes]:
        assert request.full_url == ORIGIN+"/v2/orders"
        assert request.get_method() == "POST" and timeout == 3.0
        assert ledger.summary()["unknown"] == 1
        sent.append(json.loads(request.data))
        return 201, b""

    execution = OptionsPaperExecution(
        ledger, signing.public_key().public_bytes_raw(), latch=latch, transport=transport,
    )
    with pytest.raises(PaperProbeError, match="final gate"):
        execution.dispatch(permit)
    assert not sent
    execution._screenshot_gate = ScreenshotDispatchGate(
        path, lambda: fresh(q, keys), clock_ns=lambda: T+22,
    )
    monkeypatch.setattr(execution._probe, "contract", lambda *_: None)
    monkeypatch.setattr(execution, "_read_book", lambda _: Decimal("50000"))
    monkeypatch.setattr(execution, "_clock", lambda *_, **__: None)
    execution.dispatch(permit)
    assert len(sent) == 1
    assert sent[0]["client_order_id"] == client and sent[0]["limit_price"] == "1.20"
    with pytest.raises(PaperProbeError):
        execution.dispatch(permit)
    assert len(sent) == 1


def test_manual_upload_immutable_private_and_not_authority(tmp_path: Path) -> None:
    import struct
    import zlib

    from scorpion.screenshot_upload import stage

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data))+kind+data+struct.pack(">I", zlib.crc32(kind+data))

    raw = b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    raw += chunk(b"IDAT", zlib.compress(b"\x00\xff\xff\xff"))+chunk(b"IEND", b"")
    source = tmp_path/"upload.png"
    source.write_bytes(raw)
    inbox = tmp_path/"inbox"
    inbox.mkdir(mode=0o700)
    receipt = stage(source, inbox, received_ns=T)
    assert not receipt["source_authenticity_verified"] and not receipt["authorizes_orders"]
    assert (inbox/(receipt["image_sha256"]+".png")).read_bytes() == raw
    with pytest.raises(ValueError, match="duplicate"):
        stage(source, inbox, received_ns=T+1)
    link = tmp_path/"symlink.png"
    link.symlink_to(source)
    with pytest.raises(OSError):
        stage(link, inbox)


def test_expire_only_unclaimed_never_unknown(tmp_path: Path) -> None:
    path, keys, result, head, ledger, q = enrolled(tmp_path)
    r = reserve(path, result, head, ledger)
    assert ledger.expire_unclaimed_screenshots(now_ns=T+22) == 0
    assert ledger.expire_unclaimed_screenshots(now_ns=T+60*10**9) == 1
    assert ledger.summary()["reserved_cents"] == 0
    assert ledger.expire_unclaimed_screenshots(now_ns=T+61*10**9) == 0
    with pytest.raises(ValueError):
        reserve(path, result, head, ledger)
    ledger2 = OptionPaperLedger(tmp_path/"orders2.db", "paper-test", 100_000)
    reserve(path, result, head, ledger2)
    ledger2.review(r["client_id"], "operator")
    rows, book = ledger2.execution_view()
    gate = ScreenshotDispatchGate(path, lambda: fresh(q, keys), clock_ns=lambda: T+22)
    with gate.prove(rows[0]) as proof:
        ledger2.claim_dispatch(r["client_id"], "SUBMIT", book, "a"*64,
                               screenshot_quote_sha256=proof.quote_sha256,
                              screenshot_quote_receipt=proof.receipt.journal_record())
    assert ledger2.expire_unclaimed_screenshots(now_ns=T+60*10**9) == 0
    assert ledger2.summary()["unknown"] == 1 and ledger2.summary()["reserved_cents"] == 24_200


def test_observatory_counts_shared_root_and_unobserved_reservations(tmp_path: Path) -> None:
    from scorpion.screenshot_execution_observatory import report

    path, _, result, head, ledger, _ = enrolled(tmp_path)
    reserve(path, result, head, ledger)
    ledger.register_call("other-call", "ABC270115P00100000", 10_000_000)
    ledger.prepare(Intent("other-call", "other-event", "ENTRY", 1, 100, 100))
    r = report(ledger)
    assert r["screenshot_entries"] == 1 and r["broker_observed_filled_contracts"] == 0
    assert r["same_root_multi_call_collisions"] == ["ABC"]
    assert r["gross_purchase_reservations_cents_by_root"] == {"ABC": 34_300}
    assert not r["net_portfolio_risk_verified"]



def test_refresh_after_initial_expiry_does_not_extend_source_or_price(tmp_path: Path) -> None:
    from scorpion.screenshot_execution_observatory import report

    path, keys, result, head, ledger, q = enrolled(tmp_path)
    now = T+4*10**9
    with pytest.raises(ValueError, match="stale"):
        broker.prepare_review(path, head, result["report_sha256"], probe=probe(),
                              pinned_account="paper-test", max_fee_cents_per_contract=100,
                              clock_ns=lambda: now, ledger=ledger)
    refresh = fresh(q, keys, event_ns=now-2, known_ns=now-1, ask_size=1)
    r = broker.prepare_review(
        path, head, result["report_sha256"], probe=probe(), pinned_account="paper-test",
        max_fee_cents_per_contract=100, clock_ns=lambda: now, ledger=ledger,
        quote_reader=lambda: refresh,
    )
    assert r["review"]["quantity"] == 1 and r["review"]["limit_cents"] == 120
    ledger.review(r["client_id"], "operator")
    rows, book = ledger.execution_view()
    assert rows[0]["screenshot_reservation_quote"] == r["review"]["reservation_quote"]
    gate = ScreenshotDispatchGate(path, lambda: refresh, clock_ns=lambda: now+10)
    with pytest.raises(ValueError, match="reused"), gate.prove(rows[0]):
        pytest.fail("reservation quote reused")
    later = fresh(q, keys, quote_id_sha256="e"*64, event_ns=now+3, known_ns=now+4)
    gate = ScreenshotDispatchGate(path, lambda: later, clock_ns=lambda: now+10)
    with gate.prove(rows[0]) as proof:
        ledger.claim_dispatch(r["client_id"], "SUBMIT", book, "a"*64,
                              screenshot_quote_sha256=proof.quote_sha256,
                              screenshot_quote_receipt=proof.receipt.journal_record())
    audit = report(ledger)
    assert audit["signed_quote_age_at_decision"]["dispatch"]["p95_ns"] == 7
    assert audit["reservation_to_dispatch_decision"]["count"] == 1
    assert not audit["broker_network_latency_verified"]


@pytest.mark.parametrize("changes", [
    {"ask_microusd": 1_210_000}, {"ask_size": 0}, {"session_open": False},
    {"contract_key": "XYZ|CALL|100|2027-01-15"},
])
def test_refresh_refuses_unacceptable_market(tmp_path: Path, changes: Any) -> None:
    path, keys, result, head, ledger, q = enrolled(tmp_path)
    now = T+4*10**9
    quote = fresh(q, keys, event_ns=now-2, known_ns=now-1, **changes)
    with pytest.raises(ValueError):
        broker.prepare_review(
            path, head, result["report_sha256"], probe=probe(), pinned_account="paper-test",
            max_fee_cents_per_contract=100, clock_ns=lambda: now, ledger=ledger,
            quote_reader=lambda: quote,
        )
    assert ledger.summary()["reserved_cents"] == 0


def test_receipt_corruption_fails_closed(tmp_path: Path) -> None:
    import sqlite3

    path, keys, result, head, ledger, q = enrolled(tmp_path)
    r = reserve(path, result, head, ledger)
    ledger.review(r["client_id"], "operator")
    rows, book = ledger.execution_view()
    gate = ScreenshotDispatchGate(path, lambda: fresh(q, keys), clock_ns=lambda: T+22)
    with gate.prove(rows[0]) as proof:
        ledger.claim_dispatch(r["client_id"], "SUBMIT", book, "a"*64,
                              screenshot_quote_sha256=proof.quote_sha256,
                              screenshot_quote_receipt=proof.receipt.journal_record())
    with sqlite3.connect(ledger.path) as db:
        db.execute("UPDATE option_screenshot_quote_receipts SET decision_ns=decision_ns+1")
    with pytest.raises(ValueError, match="integrity"):
        ledger.execution_view()
