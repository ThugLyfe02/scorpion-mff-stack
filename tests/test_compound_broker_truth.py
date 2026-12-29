from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.compound import broker_truth as truth
from scorpion.compound.evidence_room import inventory
from scorpion.compound.ledger import IntegrityError, Lake, utc

T = datetime(2026, 10, 1, 14, tzinfo=UTC)
ACCOUNT = "a" * 64


def payload(offset=0, *, empty=False):
    start = T + timedelta(minutes=offset)
    return {
        "account_hash": ACCOUNT,
        "session_id": f"session-{offset}",
        "start": utc(start),
        "end": utc(start + timedelta(minutes=1)),
        "captured": utc(start + timedelta(minutes=1, seconds=1)),
        "complete": True,
        "orders": []
        if empty
        else [
            {
                "order_id": "o",
                "instrument": "A",
                "side": "BUY",
                "quantity": 2,
                "filled": 1,
                "status": "CANCELED",
            }
        ],
        "fills": []
        if empty
        else [
            {
                "fill_id": "f",
                "order_id": "o",
                "instrument": "A",
                "side": "BUY",
                "quantity": 1,
                "price": "100.0200",
                "occurred": utc(start + timedelta(seconds=10)),
            }
        ],
        "opening": [],
        "closing": [] if empty else [{"instrument": "A", "quantity": 1}],
    }


def signed(a, b, local, broker):
    return truth.sign_statement("EXECUTION_JOURNAL", a, local), truth.sign_statement(
        "BROKER_OBSERVER", b, broker
    )


def test_signed_dual_statement_idempotence_and_private_inventory(tmp_path):
    local, broker = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    p = payload()
    messages = signed(p, p, local, broker)
    lake = Lake(tmp_path / "lake")
    args = (lake, *messages, local.public_key(), broker.public_key())
    result = truth.admit(*args, account_hash=ACCOUNT, now=T + timedelta(minutes=2))
    assert result["status"] == "MATCHED_PAPER_STATEMENTS"
    assert result["broker_authentication_verified"] is False
    assert result == truth.admit(*args, account_hash=ACCOUNT, now=T + timedelta(minutes=3))
    view = inventory(lake)["paper_broker_truth"]
    assert view["windows"] == 1 and view["statuses"] == {"MATCHED_PAPER_STATEMENTS": 1}
    assert ACCOUNT not in str(view)


def test_disagreements_preserve_negative_evidence_and_no_new_authority(tmp_path):
    local, broker = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    p, b = payload(), payload()
    b["closing"][0]["quantity"] = 3
    b["complete"] = False
    messages = signed(p, b, local, broker)
    lake = Lake(tmp_path / "lake")
    result = truth.admit(
        lake,
        *messages,
        local.public_key(),
        broker.public_key(),
        account_hash=ACCOUNT,
        now=T + timedelta(minutes=2),
    )
    assert result["status"] == "RECONCILIATION_REVIEW"
    assert result["findings"] == {
        "BROKER_INCOMPLETE_CAPTURE": 1,
        "BROKER_POSITION_CONSERVATION": 1,
        "CLOSING_MISMATCH": 1,
    }
    assert not result["execution_authority"] and result["failure_signatures"]
    with pytest.raises(IntegrityError, match="immutable"):
        truth.admit(
            lake,
            *signed(p, p, local, broker),
            local.public_key(),
            broker.public_key(),
            account_hash=ACCOUNT,
            now=T + timedelta(minutes=3),
        )


def test_key_role_tampering_window_and_capture_boundaries():
    local, broker = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    p = payload()
    a, b = signed(p, p, local, broker)
    tampered = deepcopy(b)
    tampered["payload"]["orders"][0]["quantity"] = 99
    with pytest.raises(IntegrityError, match="signature"):
        truth.reconcile(a, tampered, local.public_key(), broker.public_key(), account_hash=ACCOUNT)
    with pytest.raises(IntegrityError, match="independent"):
        truth.reconcile(a, b, local.public_key(), local.public_key(), account_hash=ACCOUNT)
    with pytest.raises(IntegrityError, match="unpinned"):
        truth.reconcile(a, b, local.public_key(), broker.public_key(), account_hash="b" * 64)
    with pytest.raises(IntegrityError, match="window"):
        truth.reconcile(
            a,
            truth.sign_statement("BROKER_OBSERVER", payload(2), broker),
            local.public_key(),
            broker.public_key(),
            account_hash=ACCOUNT,
        )
    p["fills"][0]["occurred"] = p["end"]
    with pytest.raises(IntegrityError, match="outside"):
        truth.sign_statement("EXECUTION_JOURNAL", p, local)


def test_empty_statement_and_gap(tmp_path):
    local, broker = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    lake = Lake(tmp_path / "lake")
    for offset in (0, 3):
        p = payload(offset, empty=True)
        result = truth.admit(
            lake,
            *signed(p, p, local, broker),
            local.public_key(),
            broker.public_key(),
            account_hash=ACCOUNT,
            now=T + timedelta(minutes=offset + 2),
        )
        assert result["status"] == "MATCHED_EMPTY_STATEMENTS"
    assert inventory(lake)["paper_broker_truth"]["continuity"] == {
        "FIRST_WINDOW": 1,
        "CAPTURE_GAP": 1,
    }
    p = payload(2, empty=True)
    with pytest.raises(IntegrityError, match="reordered"):
        truth.admit(
            lake,
            *signed(p, p, local, broker),
            local.public_key(),
            broker.public_key(),
            account_hash=ACCOUNT,
            now=T + timedelta(minutes=6),
        )


def test_contiguous_boundary_and_reused_fill_never_green(tmp_path):
    local, broker = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    lake = Lake(tmp_path / "lake")
    p = payload()
    truth.admit(
        lake,
        *signed(p, p, local, broker),
        local.public_key(),
        broker.public_key(),
        account_hash=ACCOUNT,
        now=T + timedelta(minutes=1, seconds=2),
    )
    p = payload(1)
    result = truth.admit(
        lake,
        *signed(p, p, local, broker),
        local.public_key(),
        broker.public_key(),
        account_hash=ACCOUNT,
        now=T + timedelta(minutes=2, seconds=2),
    )
    assert result["continuity"] == "CONTIGUOUS"
    assert result["status"] == "RECONCILIATION_REVIEW"
    assert result["findings"]["LOCAL_BOUNDARY_POSITION_MISMATCH"] == 1
    assert result["findings"]["BROKER_REUSED_FILL_ID"] == 1
