import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.paper_campaign_stage import ARTIFACTS, DOMAIN, verify_stage
from scorpion.provenance import canonical_json


def test_signed_stage_is_read_only_and_refuses_mutation(tmp_path):
    now = datetime(2026, 12, 10, 15, tzinfo=UTC)
    revision, head = "a"*40, "b"*64
    key = Ed25519PrivateKey.generate()

    def write(name, value):
        path = tmp_path / name
        raw = canonical_json(value).encode()
        path.write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    trust_pin = write("trust.json", {
        "schema": "scorpion.paper-preflight-trust.v1",
        "witness_id": "independent-test-witness",
        "public_key": key.public_key().public_bytes_raw().hex(),
        "valid_from": now-timedelta(days=1), "valid_through": now+timedelta(days=1),
    })
    pins = {name: write(name, {"fixture": name}) for name in ARTIFACTS}
    pins["broker.json"] = write("broker.json", {
        "authority": "PAPER_READ_ONLY", "authorizes_orders": False, "blockers": [],
        "ledger_head": head, "phase": "REGULAR_SESSION", "measured_at": now,
        "authorization_sha256": pins["worker.json"], "policy_sha256": pins["risk.json"],
    })
    ns = int(now.timestamp())*10**9
    pins["feed.json"] = write("feed.json", {
        "ok": True, "authorizes_orders": False, "usable_displayed_depth": True,
        "schema": "mbp-1", "observed_ns": ns, "event_ns": ns-1,
    })
    pins["historical-corpus.json"] = write("historical-corpus.json", {
        "usage": "HISTORICAL_DEVELOPMENT_ONLY", "holdout_eligible": False,
        "authorizes_orders": False,
    })
    payload = {
        "schema": "scorpion.paper-campaign-preflight.v1", "authority": "REVIEW_ONLY",
        "trust_sha256": trust_pin, "witness_id": "independent-test-witness",
        "code_revision": revision, "opening_head": head, "witnessed_at": now,
        "artifacts": pins,
    }

    def sign():
        return write("receipt.json", {
            "payload": payload, "signature": key.sign(
                DOMAIN+canonical_json(payload).encode()).hex(),
        })

    def check(pin, clock=now, expected=head):
        return verify_stage(
            trust=tmp_path/"trust.json", trust_pin=trust_pin,
            receipt=tmp_path/"receipt.json", receipt_pin=pin,
            artifacts=tmp_path, expected_revision=revision,
            expected_opening_head=expected, now=clock,
        )

    pin = sign()
    stage = check(pin)
    assert not stage.authorizes_orders and not stage.authorizes_promotion
    assert not stage.independent_custody_proven
    with pytest.raises(ValueError, match="freshness"):
        check(pin, now+timedelta(minutes=16))
    with pytest.raises(ValueError, match="scope"):
        check(pin, expected="c"*64)
    write("feed.json", {"tampered": True})
    with pytest.raises(ValueError, match="pin mismatch"):
        check(pin)
    pins["feed.json"] = write("feed.json", {
        "ok": True, "authorizes_orders": False, "usable_displayed_depth": True,
        "schema": "mbp-1", "observed_ns": ns, "event_ns": ns-4_000_000_000,
    })
    with pytest.raises(ValueError, match="feed preflight blocked"):
        check(sign())

    # A correctly signed packet must not attest a quote after the signing instant.
    pins["feed.json"] = write("feed.json", {
        "ok": True, "authorizes_orders": False, "usable_displayed_depth": True,
        "schema": "mbp-1", "observed_ns": ns+1, "event_ns": ns,
    })
    with pytest.raises(ValueError, match="feed preflight blocked"):
        check(sign())

    pins["feed.json"] = write("feed.json", {
        "ok": True, "authorizes_orders": False, "usable_displayed_depth": True,
        "schema": "mbp-1", "observed_ns": ns, "event_ns": ns-1,
    })
    trust_pin = write("trust.json", {
        "schema": "scorpion.paper-preflight-trust.v1",
        "witness_id": "independent-test-witness",
        "public_key": key.public_key().public_bytes_raw().hex(),
        "valid_from": now-timedelta(days=1), "valid_through": now,
    })
    payload["trust_sha256"] = trust_pin
    pin = sign()
    check(pin)
    with pytest.raises(ValueError, match="freshness"):
        check(pin, now+timedelta(microseconds=1))
