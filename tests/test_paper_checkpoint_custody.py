"""Synthetic custody proofs, rollback resistance, atomic backups and transport failures."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.delivery import PaperAccountSnapshot, PaperDeliveryLedger, PaperOrderRequest
from scorpion.paper_artifact_io import publish_private_artifact
from scorpion.paper_checkpoint import (
    PaperCheckpointWitness,
    consistent_ledger_backup,
    load_checkpoint_trust,
    load_witness_private_key,
    prepare_checkpoint,
    verify_witness_receipt,
)
from scorpion.paper_storage_safety import paper_storage_runtime
from scorpion.provenance import canonical_json

DAY = date(2026, 12, 2)
NOW = datetime(2026, 12, 2, 14, 31, tzinfo=UTC)
ACCOUNT = "00000000-0000-0000-0000-000000000001"


def encode(obj):
    return canonical_json(obj).encode()


@pytest.fixture
def custody(tmp_path):
    from scorpion.delivery import PaperRiskPolicy

    policy = PaperRiskPolicy(
        ACCOUNT, DAY, Decimal("100"), Decimal("150"), Decimal("100"), Decimal("100"),
        Decimal("5"), 4, (("XYZ", "g1"),),
    )
    ledger = PaperDeliveryLedger(tmp_path / "paper.db", policy)
    snapshot = PaperAccountSnapshot(
        ACCOUNT, NOW, Decimal("1000"), Decimal("1000"), (), (), "a" * 64, False,
    )
    opening = ledger.initialize(snapshot, now=NOW)
    key = Ed25519PrivateKey.generate()
    raw = encode({
        "schema": "scorpion.paper-checkpoint-trust.v1", "authority": "CHECKPOINT_ONLY",
        "account_ref": ACCOUNT, "session_date": DAY.isoformat(), "risk_sha256": policy.digest,
        "witness_id": "independent-fixture", "witness_public_key_hex": key.public_key(
        ).public_bytes_raw().hex(), "client_certificate_sha256": "b" * 64,
        "endpoint": "https://custodian.example/v2/paper-checkpoints",
        "registered_ts_utc": "2026-12-01T00:00:00+00:00",
        "expires_ts_utc": "2026-12-03T00:00:00+00:00",
    })
    path = tmp_path / "trust.json"
    path.write_bytes(raw)
    trust = load_checkpoint_trust(path, hashlib.sha256(raw).hexdigest())
    witness_path = tmp_path / "independent-witness.db"
    PaperCheckpointWitness.initialize(witness_path, trust)
    witness = PaperCheckpointWitness(witness_path, trust, key)
    return ledger, snapshot, opening, trust, witness


def reserve(ledger, snapshot, head, *, call="signal-a"):
    req = PaperOrderRequest(
        call, "INITIAL", "XYZ", 6, Decimal("10"), "c" * 64, "d" * 64,
        2, NOW, NOW + timedelta(minutes=3),
    )
    return ledger.reserve_dispatch(req, snapshot, now=NOW, expected_head=head)


def first_checkpoint(custody):
    ledger, _, _, trust, witness = custody
    raw = prepare_checkpoint(
        ledger_path=ledger.path, policy=ledger.policy, trust=trust, captured_at=NOW,
    )
    signed = witness.accept(raw, now=NOW + timedelta(seconds=1))
    return raw, signed, verify_witness_receipt(signed, trust)


def test_witness_extends_exact_lineage_and_retries_once(custody):
    ledger, snapshot, opening, trust, witness = custody
    raw, signed, receipt = first_checkpoint(custody)
    assert witness.accept(raw, now=NOW + timedelta(seconds=20)) == signed
    assert receipt.sequence == 1 and receipt.ledger_head == opening.chain_sha256
    assert receipt.witness_signature_verified and not receipt.custody_independence_verified
    assert not receipt.resume_authorized and not receipt.authorizes_orders
    reserved = reserve(ledger, snapshot, opening.chain_sha256)
    extension = prepare_checkpoint(
        ledger_path=ledger.path, policy=ledger.policy, trust=trust,
        captured_at=NOW + timedelta(seconds=2), previous_receipt=signed,
        previous_pin=receipt.receipt_sha256,
    )
    accepted = witness.accept(extension, now=NOW + timedelta(seconds=3))
    second = verify_witness_receipt(accepted, trust)
    assert second.sequence == 2 and second.ledger_head == reserved.chain_sha256
    with pytest.raises(ValueError, match="compare-and-swap"):
        witness.accept(raw, now=NOW + timedelta(seconds=4))
    assert ledger.status().session_buy_commitment_usd == Decimal("60")


def test_checkpoint_refuses_tamper_fork_bad_pin_and_unknown_fields(custody):
    ledger, _, _, trust, witness = custody
    raw, signed, receipt = first_checkpoint(custody)
    changed = json.loads(signed)
    changed["receipt"]["ledger_head"] = "f" * 64
    with pytest.raises(ValueError, match="signature"):
        verify_witness_receipt(encode(changed), trust)
    with pytest.raises(ValueError, match="pin"):
        verify_witness_receipt(signed, trust, expected_pin="0" * 64)
    with pytest.raises(ValueError, match="chronology"):
        verify_witness_receipt(signed, trust, as_of=NOW)
    with pytest.raises(ValueError, match="new events"):
        prepare_checkpoint(
            ledger_path=ledger.path, policy=ledger.policy, trust=trust,
            captured_at=NOW + timedelta(seconds=2), previous_receipt=signed,
            previous_pin=receipt.receipt_sha256,
        )
    wrong = json.loads(raw)
    wrong["events"][0]["payload_json"] = "{}"
    # A new witness still refuses an internally inconsistent genesis proof.
    fresh_path = witness.path.parent / "another.db"
    PaperCheckpointWitness.initialize(fresh_path, trust)
    fresh = PaperCheckpointWitness(fresh_path, trust, witness.key)
    with pytest.raises(ValueError, match="genesis policy"):
        fresh.accept(encode(wrong), now=NOW)
    wrong = json.loads(raw)
    wrong["grant_orders"] = True
    with pytest.raises(ValueError):
        fresh.accept(encode(wrong), now=NOW)
    with pytest.raises(ValueError, match="freshness"):
        fresh.accept(raw, now=NOW + timedelta(minutes=6))


def test_competing_checkpoint_extensions_use_witness_cas(custody):
    ledger, snapshot, opening, trust, witness = custody
    _, signed, receipt = first_checkpoint(custody)
    older = ledger.path.parent / "branch-copy.db"
    consistent_ledger_backup(
        ledger_path=ledger.path, policy=ledger.policy, expected_head=opening.chain_sha256,
        output=older,
    )
    branch = PaperDeliveryLedger(older, ledger.policy)
    reserve(ledger, snapshot, opening.chain_sha256, call="one")
    reserve(branch, snapshot, opening.chain_sha256, call="two")
    requests = [prepare_checkpoint(
        ledger_path=item.path, policy=item.policy, trust=trust,
        captured_at=NOW + timedelta(seconds=2), previous_receipt=signed,
        previous_pin=receipt.receipt_sha256,
    ) for item in (ledger, branch)]

    def accept(raw):
        try:
            return witness.accept(raw, now=NOW + timedelta(seconds=3))
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(accept, requests))
    assert sum(item is not None for item in responses) == 1


def test_witness_database_tamper_missing_database_and_wrong_key(custody):
    _, _, _, trust, witness = custody
    raw, _, _ = first_checkpoint(custody)
    with pytest.raises(ValueError, match="private key"):
        PaperCheckpointWitness(witness.path, trust, Ed25519PrivateKey.generate())
    with pytest.raises(FileExistsError):
        PaperCheckpointWitness.initialize(witness.path, trust)
    with sqlite3.connect(witness.path) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM witness_receipts")
        db.execute("DROP TRIGGER witness_no_update")
        db.execute("UPDATE witness_receipts SET receipt_bytes=?", (b"{}",))
    with pytest.raises(ValueError):
        witness.accept(raw, now=NOW)
    witness.path.unlink()
    with pytest.raises(ValueError, match="missing"):
        witness.accept(raw, now=NOW)
    assert not witness.path.exists()


def test_consistent_backup_preserves_wal_and_does_not_overwrite(custody):
    ledger, snapshot, opening, _, _ = custody
    output = ledger.path.parent / "forensic.db"
    # Keep another connection alive so committed events remain in the WAL.
    with sqlite3.connect(ledger.path) as held:
        held.execute("SELECT * FROM paper_delivery_head").fetchall()
        reserved = reserve(ledger, snapshot, opening.chain_sha256)
        assert Path(str(ledger.path) + "-wal").exists()
        digest = consistent_ledger_backup(
            ledger_path=ledger.path, policy=ledger.policy,
            expected_head=reserved.chain_sha256, output=output,
        )
    assert digest == hashlib.sha256(output.read_bytes()).hexdigest()
    copied = PaperDeliveryLedger(output, ledger.policy).inspect_status(
        expected_head=reserved.chain_sha256,
    )
    assert copied.events == 2 and copied.session_buy_commitment_usd == 60
    assert output.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        consistent_ledger_backup(
            ledger_path=ledger.path, policy=ledger.policy,
            expected_head=reserved.chain_sha256, output=output,
        )
    stale_output = output.with_name("stale.db")
    with pytest.raises(ValueError):
        consistent_ledger_backup(
            ledger_path=ledger.path, policy=ledger.policy,
            expected_head=opening.chain_sha256, output=stale_output,
        )
    assert not stale_output.exists()


def test_atomic_publication_failure_and_symlink_keep_existing_bytes(tmp_path, monkeypatch):
    output = tmp_path / "draft.json"
    with monkeypatch.context() as patch:
        def fail(_):
            raise OSError("synthetic disk failure")
        patch.setattr(os, "fsync", fail)
        with pytest.raises(OSError):
            publish_private_artifact(output, b"complete draft")
    assert not output.exists()
    assert not list(tmp_path.glob(".paper-publish-*"))
    target = tmp_path / "existing.json"
    target.write_bytes(b"original")
    output.symlink_to(target)
    with pytest.raises(FileExistsError):
        publish_private_artifact(output, b"replacement")
    assert target.read_bytes() == b"original"


@pytest.mark.parametrize(("version", "fixed"), [
    ("3.46.1", False), ("3.51.2", False), ("3.51.3", True), ("3.53.1", True),
    ("3.44.5", False), ("3.44.6", True), ("3.50.6", False), ("3.50.7", True),
    ("3.45.9", False), ("3.52.0", False), ("3.52.1", False),
    ("3.46.1-vendor", False), ("", False),
])
def test_sqlite_known_wal_fix_gate(version, fixed):
    result = paper_storage_runtime(version)
    assert result.wal_reset_fix_known is fixed
    assert not result.certifies_storage


def test_real_paper_transport_requires_patched_sqlite_before_credentials(monkeypatch):
    import scorpion.paper_storage_safety as storage
    from scorpion.paper_venue import AlpacaEquityPaperVenue

    monkeypatch.setattr(storage.sqlite3, "sqlite_version", "3.46.1")
    monkeypatch.delenv("SCORPION_ALPACA_PAPER_KEY", raising=False)
    monkeypatch.delenv("SCORPION_ALPACA_PAPER_SECRET", raising=False)
    with pytest.raises(ValueError, match="WAL-reset fix required"):
        AlpacaEquityPaperVenue(ACCOUNT)


def test_cli_requires_explicit_network_authorization_and_reports_storage(monkeypatch, capsys):
    import scorpion.paper_storage_safety as storage
    from scorpion.exec_cli import main

    monkeypatch.setattr(storage.sqlite3, "sqlite_version", "3.51.2")
    assert main(["paper-storage-check"]) == 1
    assert json.loads(capsys.readouterr().out)["blocker"] == "sqlite_wal_reset_fix_not_verified"
    with pytest.raises(SystemExit):
        main(["paper-custody-upload"])


def test_checkpoint_trust_refuses_http_late_registration_and_scope(custody, tmp_path):
    ledger, _, _, trust, _ = custody
    with pytest.raises(ValueError, match="policy scope"):
        prepare_checkpoint(
            ledger_path=ledger.path, policy=ledger.policy,
            trust=replace(trust, account_ref="another-account"), captured_at=NOW,
        )
    original = json.loads((tmp_path / "trust.json").read_bytes())
    for changes in (
        {"endpoint": "http://custodian.example/v2/paper-checkpoints"},
        {"endpoint": "https://user:pass@custodian.example/v2/paper-checkpoints"},
        {"registered_ts_utc": NOW.isoformat()},
    ):
        raw = encode({**original, **changes})
        path = tmp_path / "invalid-trust.json"
        path.write_bytes(raw)
        with pytest.raises(ValueError):
            load_checkpoint_trust(path, hashlib.sha256(raw).hexdigest())


def test_witness_requires_private_database_and_directory_synchronous_delete(custody):
    _, _, _, _, witness = custody
    with witness._connect() as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert db.execute("PRAGMA synchronous").fetchone() == (3,)
    raw, _, _ = first_checkpoint(custody)
    witness.path.chmod(0o644)
    try:
        with pytest.raises(ValueError, match="private"):
            witness.accept(raw, now=NOW)
    finally:
        witness.path.chmod(0o600)
    with sqlite3.connect(witness.path) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    with pytest.raises(ValueError, match="rollback journal"):
        witness.accept(raw, now=NOW)
    with sqlite3.connect(witness.path) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert db.execute("SELECT COUNT(*) FROM witness_receipts").fetchone() == (1,)


def test_signing_key_refuses_symlinks_weak_permissions_and_invalid_length(custody, tmp_path):
    _, _, _, _, witness = custody
    key = tmp_path / "witness.key"
    publish_private_artifact(key, witness.key.private_bytes_raw())
    assert load_witness_private_key(key).public_key().public_bytes_raw() == (
        witness.key.public_key().public_bytes_raw()
    )
    alias = tmp_path / "alias.key"
    alias.symlink_to(key)
    with pytest.raises(ValueError, match="private and regular"):
        load_witness_private_key(alias)
    key.chmod(0o644)
    with pytest.raises(ValueError, match="private and regular"):
        load_witness_private_key(key)
    key.chmod(0o600)
    key.write_bytes(witness.key.private_bytes_raw()+b"extra")
    with pytest.raises(ValueError):
        load_witness_private_key(key)


def test_backup_byte_limit_accounts_for_large_sqlite_pages(custody, monkeypatch):
    import scorpion.paper_checkpoint as checkpoint

    ledger, _, opening, _, _ = custody
    with sqlite3.connect(ledger.path) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA page_size=65536")
        db.execute("VACUUM")
        assert db.execute("PRAGMA page_size").fetchone() == (65536,)
    monkeypatch.setattr(checkpoint, "_MAX_BACKUP_BYTES", 65536)
    output = ledger.path.with_name("too-large.db")
    with pytest.raises(ValueError, match="byte bound"):
        consistent_ledger_backup(ledger_path=ledger.path, policy=ledger.policy,
                                  expected_head=opening.chain_sha256, output=output)
    assert not output.exists()
    assert not list(output.parent.glob(".paper-backup-*"))


def test_legacy_v1_witness_rechecks_older_receipts_before_exact_retry(custody):
    from scorpion.paper_checkpoint_witness import GENESIS, accept_extension, verify_receipt

    ledger, snapshot, opening, _, witness = custody
    path = witness.path.with_name("legacy-witness.db")
    first = encode(ledger.checkpoint_extension(anchor_sequence=0, anchor_head=GENESIS))
    signed = accept_extension(state_path=path, raw=first, policy=ledger.policy,
                               private_key=witness.key, expected_previous_receipt=GENESIS, now=NOW)
    anchor = verify_receipt(signed, public_key=witness.key.public_key().public_bytes_raw(),
                            policy=ledger.policy)
    reserve(ledger, snapshot, opening.chain_sha256)
    second = encode(ledger.checkpoint_extension(anchor_sequence=anchor.sequence,
                                                anchor_head=anchor.head))
    accept_extension(state_path=path, raw=second, policy=ledger.policy, private_key=witness.key,
                      expected_previous_receipt=anchor.receipt_sha256, now=NOW)
    corrupted = json.loads(signed)
    corrupted["payload"]["head"] = "e"*64
    with sqlite3.connect(path) as db:
        db.execute("UPDATE receipts SET receipt=? WHERE sequence=?",
                   (encode(corrupted), anchor.sequence))
    with pytest.raises(ValueError, match="signature invalid"):
        accept_extension(state_path=path, raw=second, policy=ledger.policy,
                          private_key=witness.key,
                          expected_previous_receipt=anchor.receipt_sha256, now=NOW)
