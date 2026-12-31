"""Adversarial offline witness tests with independent keypairs and storage."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.compound.ledger import Event, IntegrityError, Lake, digest, utc
from scorpion.compound.witness import (
    Journal,
    State,
    client_poll,
    export_public,
    generate_key,
    proof,
    read_message,
    read_private,
    read_public,
    signed,
    slot,
    verify_against_lake,
    witness_poll,
)

T = datetime(2026, 11, 1, 13, tzinfo=UTC)
STREAM = "private-research"


def fixture(tmp_path):
    producer, witness = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    lake = Lake(tmp_path / "lake.sqlite")
    client = Journal(tmp_path / "client.sqlite", STREAM, producer.public_key(), witness.public_key())
    server = Journal(tmp_path / "server.sqlite", STREAM, producer.public_key(), witness.public_key())
    return producer, witness, lake, client, server, tmp_path / "spool"


def add(lake, start, count):
    for i in range(start, start + count):
        at = T + timedelta(seconds=i)
        lake.append(
            [
                Event(
                    "SIGNAL",
                    "private-source",
                    str(i),
                    "PRIVATE OPTION CONTRACT",
                    utc(at),
                    utc(at),
                    "OBSERVED",
                    {"secret": "raw private message"},
                )
            ],
            now=at,
        )


def test_contiguous_roundtrip_and_private_payload_omission(tmp_path):
    producer, witness, lake, client, server, spool = fixture(tmp_path)
    add(lake, 0, 5)
    assert client_poll(lake, client, spool, producer, limit=2)["status"] == "REQUEST_PUBLISHED"
    request = read_message(slot(spool, STREAM, "request", 0))
    assert "PRIVATE" not in json.dumps(request) and "secret" not in json.dumps(request)
    assert witness_poll(server, spool, witness, now=T)["anchor"][0] == 2
    receipt = read_message(slot(spool, STREAM, "receipt", 0))
    assert client_poll(lake, client, spool, producer)["witnessed"][0] == 2
    assert (
        verify_against_lake(lake, receipt, STREAM, witness.public_key())["unwitnessed_records"] == 3
    )
    assert client_poll(lake, client, spool, producer, limit=2)["status"] == "REQUEST_PUBLISHED"
    witness_poll(server, spool, witness, now=T + timedelta(seconds=1))
    client_poll(lake, client, spool, producer)
    client_poll(lake, client, spool, producer, limit=2)
    witness_poll(server, spool, witness, now=T + timedelta(seconds=2))
    assert client_poll(lake, client, spool, producer)["unwitnessed_records"] == 0
    assert client.verify() == server.verify()
    assert server.verify().anchor == list(lake.head())
    assert client_poll(lake, client, spool, producer)["status"] == "CAUGHT_UP"


def test_commit_before_receipt_publication_recovery(tmp_path):
    producer, witness, lake, client, server, spool = fixture(tmp_path)
    add(lake, 0, 2)
    client_poll(lake, client, spool, producer)
    request = read_message(slot(spool, STREAM, "request", 0))
    receipt = server.issue(request, witness, now=T)
    assert not slot(spool, STREAM, "receipt", 0).exists()
    assert (
        witness_poll(server, spool, witness, now=T + timedelta(seconds=5))["status"]
        == "WAITING_FOR_PROOF"
    )
    assert read_message(slot(spool, STREAM, "receipt", 0)) == receipt
    assert client_poll(lake, client, spool, producer)["status"] == "RECEIPT_ACCEPTED"
    assert server.issue(request, witness, now=T + timedelta(seconds=6)) == receipt


def test_authorized_fork_and_tampered_signature_are_rejected(tmp_path):
    producer, witness, lake, client, server, spool = fixture(tmp_path)
    add(lake, 0, 3)
    client_poll(lake, client, spool, producer, limit=2)
    original = read_message(slot(spool, STREAM, "request", 0))
    forged = json.loads(json.dumps(original))
    forged["payload"]["headers"][0]["event_id"] = "2" * 64
    with pytest.raises(IntegrityError, match="signature"):
        server.issue(forged, witness, now=T)
    # Even a producer-signed altered header cannot reproduce existing commitment.
    bad = signed("REQUEST", STREAM, forged["payload"], producer)
    with pytest.raises(IntegrityError, match="commitment"):
        server.issue(bad, witness, now=T)
    alternative = proof(lake, State(), limit=1)
    server.issue(original, witness, now=T)
    with pytest.raises(IntegrityError, match="forks"):
        server.issue(signed("REQUEST", STREAM, alternative, producer), witness, now=T)
    assert server.verify().sequence == 2


def test_separate_keys_stream_binding_and_rollback_detection(tmp_path):
    producer, witness, lake, client, server, spool = fixture(tmp_path)
    add(lake, 0, 2)
    client_poll(lake, client, spool, producer)
    request = read_message(slot(spool, STREAM, "request", 0))
    with pytest.raises(IntegrityError, match="signer"):
        server.issue(request, producer, now=T)
    other = signed("REQUEST", "other", request["payload"], producer)
    with pytest.raises(IntegrityError, match="identity"):
        server.issue(other, witness, now=T)
    receipt = server.issue(request, witness, now=T)
    with pytest.raises(IntegrityError, match="anchor"):
        verify_against_lake(Lake(tmp_path / "rollback.sqlite"), receipt, STREAM, witness.public_key())
    with pytest.raises(ValueError, match="different"):
        Journal(tmp_path / "same.sqlite", STREAM, producer.public_key(), producer.public_key())
    with pytest.raises(IntegrityError, match="identity"):
        Journal(client.path, "other", producer.public_key(), witness.public_key())


def test_concurrent_issue_exactly_one_receipt(tmp_path):
    producer, witness, lake, client, server, spool = fixture(tmp_path)
    add(lake, 0, 4)
    client_poll(lake, client, spool, producer)
    request = read_message(slot(spool, STREAM, "request", 0))

    def issue(i):
        return server.issue(request, witness, now=T + timedelta(seconds=i))

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(issue, range(10)))
    assert len({digest(x) for x in results}) == 1
    assert server.verify().sequence == 4
    with server.connection() as db, pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM witness_receipts")


def test_private_key_permissions_and_no_overwrite(tmp_path):
    path, pub = tmp_path / "secret", tmp_path / "public"
    assert generate_key(path)["private_key_created"]
    assert export_public(path, pub)
    assert read_private(path).public_key().public_bytes_raw() == read_public(pub).public_bytes_raw()
    with pytest.raises(FileExistsError):
        generate_key(path)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="owner-only"):
        read_private(path)


def test_malicious_receipt_and_local_prefix_mutation_fail_closed(tmp_path):
    producer, witness, lake, client, server, spool = fixture(tmp_path)
    add(lake, 0, 3)
    client_poll(lake, client, spool, producer)
    original = read_message(slot(spool, STREAM, "request", 0))
    real = server.issue(original, witness, now=T)
    p = dict(real["payload"])
    p["request_id"] = "f" * 64
    forged = signed("RECEIPT", STREAM, p, witness)
    with pytest.raises(IntegrityError, match="exact extension"):
        client.accept(original, forged)
    assert client.verify().sequence == 0
    with lake.connection() as db:
        db.execute("DROP TRIGGER compound_no_update")
        db.execute("UPDATE compound_events SET payload='{}' WHERE seq=1")
    with pytest.raises(IntegrityError, match="broken"):
        client_poll(lake, client, spool, producer)


def test_signed_witness_room_matches_anchor_and_discloses_unwitnessed_suffix(tmp_path):
    from scorpion.compound.witness import publish_witnessed_inventory

    producer, witness, lake, client, server, spool = fixture(tmp_path)
    with pytest.raises(IntegrityError, match="no independently"):
        publish_witnessed_inventory(lake, client, tmp_path / "room")
    add(lake, 0, 2)
    client_poll(lake, client, spool, producer)
    witness_poll(server, spool, witness, now=T + timedelta(seconds=4))
    client_poll(lake, client, spool, producer)
    add(lake, 2, 1)
    result = publish_witnessed_inventory(lake, client, tmp_path / "room")
    assert publish_witnessed_inventory(lake, client, tmp_path / "room") == result
    from pathlib import Path

    content = json.loads(Path(result["path"]).read_text())
    assert content["signed_witness"]["inventory_unwitnessed_records"] == 1
    assert content["signed_witness"]["external_timestamp_certified"] is False
    assert content["signed_witness"]["witness_key_id"]
    assert "PRIVATE OPTION CONTRACT" not in json.dumps(content)
