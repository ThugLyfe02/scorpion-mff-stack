"""Verify an independently signed, read-only campaign preflight packet.

This is an offline review boundary, not a worker authorization or proof that
the signer actually controlled an independent machine. Never loads credentials.
"""
from __future__ import annotations

import argparse
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .aegis_arena import _pin
from .execution_meta_labels import _bounded_bytes, _fields, _hex, _stamp, _text, _unique_json
from .provenance import canonical_json

DOMAIN = b"scorpion.paper-campaign-preflight.v1\x00"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _epoch_ns(stamp: datetime) -> int:
    delta = stamp - _EPOCH
    return ((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds) * 1000
ARTIFACTS = (
    "broker.json", "feed.json", "host.json", "risk.json", "worker.json",
    "opening-checkpoint.json", "historical-corpus.json",
)


@dataclass(frozen=True, slots=True)
class CampaignStage:
    receipt_sha256: str
    witness_id: str
    code_revision: str
    witnessed_at: datetime
    authority: str = "REVIEW_ONLY"
    status: str = "SIGNED_PREFLIGHT_FOR_OPERATOR_REVIEW"
    independent_custody_proven: bool = False
    authorizes_orders: bool = False
    authorizes_promotion: bool = False


def verify_stage(
    *, trust: Path, trust_pin: str, receipt: Path, receipt_pin: str,
    artifacts: Path, expected_revision: str, expected_opening_head: str,
    now: datetime,
) -> CampaignStage:
    _hex(expected_revision, 20)
    _hex(expected_opening_head, 32)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("aware review clock required")
    root = _pin(trust, trust_pin, 8192)
    _fields(root, {"schema", "witness_id", "public_key", "valid_from", "valid_through"})
    if root["schema"] != "scorpion.paper-preflight-trust.v1":
        raise ValueError("campaign trust schema")
    envelope = _pin(receipt, receipt_pin, 16384)
    _fields(envelope, {"payload", "signature"})
    payload = envelope["payload"]
    if not isinstance(payload, dict):
        raise ValueError("campaign payload")
    _fields(payload, {"schema", "authority", "trust_sha256", "witness_id", "code_revision",
                      "opening_head", "witnessed_at", "artifacts"})
    signed_at = _stamp(payload["witnessed_at"])
    witness = _text(root["witness_id"])
    if (
        payload["schema"] != "scorpion.paper-campaign-preflight.v1"
        or payload["authority"] != "REVIEW_ONLY"
        or payload["trust_sha256"] != trust_pin or payload["witness_id"] != witness
        or payload["code_revision"] != expected_revision
        or payload["opening_head"] != expected_opening_head
        or not _stamp(root["valid_from"]) <= signed_at <= now <= _stamp(root["valid_through"])
        or not signed_at <= now <= signed_at + timedelta(minutes=15)
    ):
        raise ValueError("campaign scope or freshness")
    try:
        Ed25519PublicKey.from_public_bytes(_hex(root["public_key"], 32)).verify(
            _hex(envelope["signature"], 64), DOMAIN + canonical_json(payload).encode(),
        )
    except InvalidSignature as exc:
        raise ValueError("campaign witness signature") from exc
    pins = payload["artifacts"]
    if not isinstance(pins, dict) or set(pins) != set(ARTIFACTS):
        raise ValueError("campaign artifact roster")
    reports: dict[str, dict[str, object]] = {}
    for name in ARTIFACTS:
        pin = pins[name]
        _hex(pin, 32)
        raw = _bounded_bytes(artifacts / name, 4 * 1024 * 1024)
        if hashlib.sha256(raw).hexdigest() != pin:
            raise ValueError("campaign artifact pin mismatch")
        reports[name] = _unique_json(raw)
    if len({str(value) for value in pins.values()}) != len(ARTIFACTS):
        raise ValueError("campaign artifact identity reuse")
    broker, feed = reports["broker.json"], reports["feed.json"]
    if (
        broker.get("authority") != "PAPER_READ_ONLY"
        or broker.get("authorizes_orders") is not False
        or broker.get("blockers") != []
        or broker.get("ledger_head") != expected_opening_head
        or broker.get("phase") != "REGULAR_SESSION"
        or broker.get("authorization_sha256") != pins["worker.json"]
        or broker.get("policy_sha256") != pins["risk.json"]
        or not signed_at - timedelta(minutes=10) <= _stamp(broker.get("measured_at")) <= signed_at
    ):
        raise ValueError("campaign broker preflight blocked")
    observed, event = feed.get("observed_ns"), feed.get("event_ns")
    if (
        feed.get("ok") is not True or feed.get("authorizes_orders") is not False
        or feed.get("usable_displayed_depth") is not True
        or feed.get("schema") != "mbp-1"
        or not isinstance(observed, int) or isinstance(observed, bool)
        or not isinstance(event, int) or isinstance(event, bool)
        or not 0 <= observed - event <= 3_000_000_000
        or not _epoch_ns(signed_at - timedelta(minutes=10)) <= observed
        <= _epoch_ns(signed_at)
    ):
        raise ValueError("campaign feed preflight blocked")
    corpus = reports["historical-corpus.json"]
    if (
        corpus.get("usage") != "HISTORICAL_DEVELOPMENT_ONLY"
        or corpus.get("holdout_eligible") is not False
        or corpus.get("authorizes_orders") is not False
    ):
        raise ValueError("campaign historical boundary")
    return CampaignStage(receipt_pin, witness, expected_revision, signed_at)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("trust", "receipt", "artifacts"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("trust-pin", "receipt-pin", "expected-revision", "expected-opening-head"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    try:
        report = verify_stage(
            trust=args.trust, trust_pin=args.trust_pin, receipt=args.receipt,
            receipt_pin=args.receipt_pin, artifacts=args.artifacts,
            expected_revision=args.expected_revision,
            expected_opening_head=args.expected_opening_head,
            now=datetime.now(UTC),
        )
    except (OSError, ValueError) as exc:
        print(canonical_json({"ok": False, "reason": type(exc).__name__, "authorizes_orders": False}))
        return 1
    print(canonical_json(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
