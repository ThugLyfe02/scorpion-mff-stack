"""Offline institutional tenant boundary: fixed scopes, signed requests and replay quotas.

Caller inputs are envelopes, not filesystem paths. A trusted operator supplies
the private report, active policy and licensing public key. This is not a
network service, billing platform, redistribution permission or privacy proof.
"""
from __future__ import annotations

import argparse
import os
import stat
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .execution_meta_labels import _fields, _hex, _unique_json
from .institutional_evidence_vault import _read, _stamp
from .market_asset_license import PRODUCTS, redeem
from .market_asset_memory import _connect
from .market_intelligence_assets import digest, integer, opaque
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash

DOMAIN = b"scorpion.tenant-request.v1\x00"
MAX_TENANTS = 128
MAX_QUOTA = 10_000


def policy_rows(policy: dict[str, Any]) -> dict[str, dict[str, Any]]:
    _fields(policy, {"schema", "authority", "licensing_key", "tenants"})
    if (policy["schema"], policy["authority"]) != (
        "scorpion.tenant-policy.v1", "AGGREGATE_REVIEW_ONLY",
    ):
        raise ValueError("tenant policy scope")
    license_key = _hex(policy["licensing_key"], 32)
    rows = policy["tenants"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_TENANTS:
        raise ValueError("tenant roster")
    result = {}
    keys = {license_key}
    reports = set()
    for row in rows:
        _fields(row, {"tenant", "request_key", "report_sha256", "products", "quota", "revoked"})
        tenant = opaque(row["tenant"])
        key = _hex(row["request_key"], 32)
        report = digest(row["report_sha256"])
        products = row["products"]
        if (tenant in result or key in keys or report in reports
                or not isinstance(products, list) or not products
                or not all(isinstance(x, str) for x in products)
                or products != sorted(set(products)) or not set(products) <= PRODUCTS
                or type(row["revoked"]) is not bool):
            raise ValueError("tenant policy identity or scope")
        integer(row["quota"], 1, MAX_QUOTA)
        result[tenant] = row
        keys.add(key)
        reports.add(report)
    return result


def signing_bytes(payload: dict[str, Any]) -> bytes:
    _fields(payload, {"schema", "authority", "tenant", "nonce", "report_sha256", "product",
                      "license_sha256", "issued_at", "expires_at"})
    if (payload["schema"], payload["authority"]) != (
        "scorpion.tenant-request.v1", "AGGREGATE_REVIEW_ONLY",
    ):
        raise ValueError("tenant request scope")
    opaque(payload["tenant"])
    opaque(payload["nonce"])
    digest(payload["report_sha256"])
    digest(payload["license_sha256"])
    if payload["product"] not in PRODUCTS:
        raise ValueError("tenant product")
    life = _stamp(payload["expires_at"])-_stamp(payload["issued_at"])
    if not timedelta(0) < life <= timedelta(minutes=5):
        raise ValueError("tenant request lifetime")
    return DOMAIN+canonical_json(payload).encode()


def initialize(path: Path, policy: dict[str, Any]) -> str:
    """Create immutable initial active policy; no implicit resets or creation."""
    policy_rows(policy)
    parent = path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid()
            or parent.st_mode & 0o077):
        raise ValueError("private tenant state directory required")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    pin = stable_hash(policy)
    with closing(_connect(path)) as db, db:
        db.executescript("CREATE TABLE policy (id INTEGER PRIMARY KEY CHECK(id=1), "
                         "pin TEXT NOT NULL);"
                         "CREATE TABLE admissions (tenant TEXT NOT NULL, nonce TEXT NOT NULL, "
                         "PRIMARY KEY(tenant,nonce));")
        db.execute("INSERT INTO policy VALUES (1,?)", (pin,))
    return pin


def activate(path: Path, old: dict[str, Any], new: dict[str, Any]) -> str:
    """CAS policy rotation; existing tenant scope can only narrow, never reset usage."""
    before, after = policy_rows(old), policy_rows(new)
    if old["licensing_key"] != new["licensing_key"] or not set(before) <= set(after):
        raise ValueError("cannot remove tenant history or rotate issuer in place")
    for tenant, previous in before.items():
        nxt = after[tenant]
        if (previous["request_key"] != nxt["request_key"]
                or previous["report_sha256"] != nxt["report_sha256"]
                or not set(nxt["products"]) <= set(previous["products"])
                or nxt["quota"] > previous["quota"]
                or (previous["revoked"] and not nxt["revoked"])):
            raise ValueError("existing tenant scope can only narrow")
    pin = stable_hash(new)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        cur = db.execute("UPDATE policy SET pin=? WHERE id=1 AND pin=?", (pin, stable_hash(old)))
        if cur.rowcount != 1:
            raise ValueError("stale tenant policy")
    return pin


def authorize(path: Path, policy: dict[str, Any], report: dict[str, Any],
              license_envelope: dict[str, Any], request: dict[str, Any], *,
              as_of: datetime) -> dict[str, object]:
    tenants = policy_rows(policy)
    _fields(request, {"payload", "signature"})
    payload = request["payload"]
    message = signing_bytes(payload)
    tenant = tenants.get(payload["tenant"])
    if (tenant is None or tenant["revoked"] or as_of.utcoffset() is None
            or not _stamp(payload["issued_at"]) <= as_of < _stamp(payload["expires_at"])
            or payload["report_sha256"] != tenant["report_sha256"]
            or report.get("report_sha256") != tenant["report_sha256"]
            or payload["product"] not in tenant["products"]
            or payload["license_sha256"] != stable_hash(license_envelope)):
        raise ValueError("tenant scope denied")
    try:
        Ed25519PublicKey.from_public_bytes(_hex(tenant["request_key"], 32)).verify(
            _hex(request["signature"], 64), message)
    except InvalidSignature:
        raise ValueError("tenant request signature denied") from None
    output = redeem(report, license_envelope, public_key=_hex(policy["licensing_key"], 32),
                    audience=payload["tenant"], product=payload["product"], as_of=as_of)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT pin FROM policy WHERE id=1").fetchone() != (stable_hash(policy),):
            raise ValueError("inactive policy")
        count = db.execute("SELECT COUNT(*) FROM admissions WHERE tenant=?",
                           (payload["tenant"],)).fetchone()[0]
        if count >= tenant["quota"]:
            raise ValueError("tenant quota exhausted")
        if db.execute("SELECT 1 FROM admissions WHERE tenant=? AND nonce=?",
                      (payload["tenant"], payload["nonce"])).fetchone():
            raise ValueError("tenant nonce already used")
        db.execute("INSERT INTO admissions VALUES (?,?)", (payload["tenant"], payload["nonce"]))
    return output


def _policy(path: Path, pin: str) -> dict[str, Any]:
    policy = _unique_json(_read(path, 256 << 10, private=True))
    if stable_hash(policy) != digest(pin):
        raise ValueError("operator policy pin mismatch")
    return policy


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    init, rotate, serve = (sub.add_parser(x) for x in ("init", "activate", "redeem"))
    for command in (init, rotate, serve):
        command.add_argument("--state", type=Path, required=True)
        command.add_argument("--policy", type=Path, required=True)
        command.add_argument("--policy-sha256", required=True)
    rotate.add_argument("--new-policy", type=Path, required=True)
    rotate.add_argument("--new-policy-sha256", required=True)
    for label in ("report", "license", "request", "out"):
        serve.add_argument("--"+label, type=Path, required=True)
    args = parser.parse_args()
    try:
        policy = _policy(args.policy, args.policy_sha256)
        if args.command == "init":
            pin = initialize(args.state, policy)
        elif args.command == "activate":
            pin = activate(args.state, policy, _policy(args.new_policy, args.new_policy_sha256))
        else:
            result = authorize(args.state, policy,
                               _unique_json(_read(args.report, 16 << 20, private=True)),
                               _unique_json(_read(args.license, 32768, private=True)),
                               _unique_json(_read(args.request, 32768, private=True)),
                               as_of=datetime.now(UTC))
            # Admission is consumed even if publication fails: no retry bypass.
            publish_private_artifact(args.out, canonical_json(result).encode())
            pin = stable_hash(policy)
        print(canonical_json({"status": "TENANT_OPERATION_COMPLETE", "policy_sha256": pin,
                              "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"TENANT_OPERATION_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
