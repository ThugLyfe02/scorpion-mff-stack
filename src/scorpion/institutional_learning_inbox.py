"""Durable research-only learning receiver; immutable pinned trust and revocation.

The external expected journal head and policy pin must live outside this store.
No network, broker access, implicit trust discovery, model training or execution.
"""
from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import institutional_transfer_passport as passport
from .execution_meta_labels import _fields, _hex, _unique_json
from .institutional_filings import MAX_NS
from .market_asset_memory import GENESIS, _connect
from .market_intelligence_assets import digest, integer, opaque
from .provenance import canonical_json, stable_hash

POLICY = "scorpion.learning-inbox-policy.v1"
ADMIT = "scorpion.learning-inbox-admission.v1"
REVOKE = "scorpion.learning-inbox-revocation.v1"
MAX_PLANS = 1024
MAX_ENTRIES = 2*MAX_PLANS
MAX_BYTES = 8 << 20
MAX_ROW = 32 << 10


def validate_policy(policy: dict[str, Any], pin: str) -> dict[str, dict[str, Any]]:
    _fields(policy, {"schema", "authority", "receiver", "revocation_key", "valid_from_ns",
                     "valid_until_ns", "trusted_plans"})
    if (policy["schema"], policy["authority"], stable_hash(policy)) != (
            POLICY, "RESEARCH_ONLY", digest(pin)):
        raise ValueError("inbox policy binding")
    opaque(policy["receiver"])
    admin = _hex(policy["revocation_key"], 32)
    start = integer(policy["valid_from_ns"], 1, MAX_NS)
    integer(policy["valid_until_ns"], start+1, MAX_NS)
    roster = policy["trusted_plans"]
    if not isinstance(roster, list) or not 1 <= len(roster) <= MAX_PLANS:
        raise ValueError("inbox trust roster")
    plans = {}
    for entry in roster:
        _fields(entry, {"plan_sha256", "passport_policy_sha256", "reviewer_key", "data_class"})
        plan = digest(entry["plan_sha256"])
        digest(entry["passport_policy_sha256"])
        if (plan in plans or _hex(entry["reviewer_key"], 32) == admin
                or entry["data_class"] not in ("SYNTHETIC", "DECLARED_EXTERNAL_PAPER")):
            raise ValueError("inbox duplicate, key conflict or data class")
        plans[plan] = entry
    if len({r["passport_policy_sha256"] for r in roster}) != len(roster):
        raise ValueError("inbox reused passport policy")
    return plans


def initialize(path: Path, policy: dict[str, Any], pin: str) -> None:
    validate_policy(policy, pin)
    info = path.parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ValueError("private inbox directory required")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(_connect(path)) as db, db:
        db.execute("CREATE TABLE trust (pin TEXT PRIMARY KEY)")
        db.execute("INSERT INTO trust VALUES (?)", (pin,))
        db.execute("CREATE TABLE inbox (seq INTEGER PRIMARY KEY, parent TEXT NOT NULL, "
                   "head TEXT UNIQUE NOT NULL, payload BLOB NOT NULL)")


def signing_bytes(receipt: dict[str, Any]) -> bytes:
    return b"scorpion.learning-inbox-revoke.v1\0"+canonical_json(receipt).encode()


class _State:
    def __init__(self, policy: dict[str, Any], pin: str) -> None:
        self.policy = policy
        self.pin = pin
        self.trust = validate_policy(policy, pin)
        self.admitted: dict[str, dict[str, Any]] = {}
        self.revoked: dict[str, dict[str, Any]] = {}
        self.clock = policy["valid_from_ns"]

    def consume(self, row: dict[str, Any]) -> None:
        schema = row.get("schema")
        if schema == ADMIT:
            _fields(row, {"schema", "authority", "policy_sha256", "admitted_ns", "capsule"})
        elif schema == REVOKE:
            _fields(row, {"schema", "authority", "receipt", "signature"})
        else:
            raise ValueError("inbox row schema")
        if row["authority"] != "RESEARCH_ONLY":
            raise ValueError("inbox authority")
        if schema == ADMIT:
            if row["policy_sha256"] != self.pin:
                raise ValueError("inbox admission policy")
            clock = integer(row["admitted_ns"], self.clock, self.policy["valid_until_ns"]-1)
            capsule = row["capsule"]
            plan = digest(capsule["receipt"]["transfer_plan_sha256"])
            trust = self.trust.get(plan)
            if trust is None or plan in self.admitted or plan in self.revoked:
                raise ValueError("inbox unknown, duplicated or revoked plan")
            passport.verify_capsule(capsule, trusted_key=trust["reviewer_key"],
                                    expected_policy=trust["passport_policy_sha256"],
                                    expected_plan=plan, expected_data_class=trust["data_class"],
                                    as_of_ns=clock)
            self.admitted[plan] = row
        else:
            receipt = row["receipt"]
            _fields(receipt, {"schema", "policy_sha256", "plan_sha256", "revoked_ns",
                              "reason_sha256"})
            if (receipt["schema"], receipt["policy_sha256"]) != (
                    "scorpion.learning-inbox-revocation-receipt.v1", self.pin):
                raise ValueError("inbox revocation scope")
            plan = digest(receipt["plan_sha256"])
            digest(receipt["reason_sha256"])
            clock = integer(receipt["revoked_ns"], self.clock, MAX_NS)
            if plan not in self.trust or plan in self.revoked:
                raise ValueError("inbox unknown or already revoked plan")
            try:
                Ed25519PublicKey.from_public_bytes(_hex(self.policy["revocation_key"], 32)).verify(
                    _hex(row["signature"], 64), signing_bytes(receipt))
            except InvalidSignature as exc:
                raise ValueError("inbox revocation signature") from exc
            self.revoked[plan] = receipt
        self.clock = clock


def _link(seq: int, parent: str, row: dict[str, Any]) -> str:
    return stable_hash(("scorpion.learning-inbox.v1", seq, parent, row))


def _scan(db: sqlite3.Connection, policy: dict[str, Any], pin: str,
          expected: str) -> tuple[int, int, _State]:
    digest(expected)
    state = _State(policy, pin)
    if db.execute("SELECT pin FROM trust").fetchall() != [(pin,)]:
        raise ValueError("inbox stored trust differs")
    count, size, largest = db.execute(
        "SELECT COUNT(*), COALESCE(SUM(length(payload)),0), COALESCE(MAX(length(payload)),0)"
        " FROM inbox").fetchone()
    if count > MAX_ENTRIES or size > MAX_BYTES or largest > MAX_ROW:
        raise ValueError("inbox storage bound")
    prev = GENESIS
    for seq, (index, parent, head, raw) in enumerate(db.execute(
            "SELECT seq,parent,head,payload FROM inbox ORDER BY seq"), 1):
        row = _unique_json(raw)
        if (index != seq or parent != prev or head != _link(seq, prev, row)
                or raw != canonical_json(row).encode()):
            raise ValueError("inbox chain integrity")
        state.consume(row)
        prev = head
    if prev != expected:
        raise ValueError("inbox expected head mismatch")
    return count, size, state


def append(path: Path, policy: dict[str, Any], pin: str, expected: str,
           row: dict[str, Any], *, as_of_ns: int) -> str:
    raw = canonical_json(row).encode()
    if len(raw) > MAX_ROW:
        raise ValueError("inbox row bound")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        count, size, state = _scan(db, policy, pin, expected)
        if count >= MAX_ENTRIES or size+len(raw) > MAX_BYTES:
            raise ValueError("inbox total bound")
        state.consume(_unique_json(raw))
        if state.clock != integer(as_of_ns, 1, MAX_NS):
            raise ValueError("inbox clock binding")
        head = _link(count+1, expected, row)
        db.execute("INSERT INTO inbox VALUES (?,?,?,?)", (count+1, expected, head, raw))
    return head


def report(path: Path, policy: dict[str, Any], pin: str, expected: str, *,
           as_of_ns: int) -> dict[str, Any]:
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        _, _, state = _scan(db, policy, pin, expected)
    integer(as_of_ns, 1, MAX_NS)
    if as_of_ns < state.clock:
        raise ValueError("inbox report clock regression")
    entries = []
    for plan, trust in sorted(state.trust.items()):
        row = state.admitted.get(plan)
        receipt = None if row is None else row["capsule"]["receipt"]
        if plan in state.revoked:
            status = "REVOKED"
        elif as_of_ns >= policy["valid_until_ns"]:
            status = "TRUST_EXPIRED"
        elif receipt is None:
            status = "NOT_RECEIVED"
        elif as_of_ns >= receipt["expires_ns"]:
            status = "EXPIRED"
        else:
            status = receipt["decision"]
        entries.append({"plan_sha256": plan, "data_class": trust["data_class"], "status": status,
                        "receipt_sha256": stable_hash(receipt) if receipt is not None else None,
                        "revocation_sha256": stable_hash(state.revoked[plan])
                        if plan in state.revoked else None})
    result = {"schema": "scorpion.learning-inbox-report.v1", "authority": "RESEARCH_ONLY",
              "journal_head": expected, "policy_sha256": pin, "as_of_ns": as_of_ns,
              "entries": entries, "source_authenticity_verified": False,
              "economic_validity_verified": False, "authorizes_orders": False,
              "authorizes_training": False, "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}


def main() -> int:
    """Operator CLI; only digest/status on stdout, private files for reports."""
    import argparse
    import hashlib

    from .institutional_evidence_vault import _read
    from .paper_artifact_io import publish_private_artifact

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("initialize", "append", "report"))
    parser.add_argument("--journal", required=True, type=Path)
    parser.add_argument("--policy", required=True, type=Path)
    parser.add_argument("--policy-pin", required=True)
    parser.add_argument("--expected-head", required=True)
    parser.add_argument("--as-of-ns", required=True, type=int)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        policy: dict[str, Any] = _unique_json(_read(args.policy, MAX_BYTES, private=True))
        validate_policy(policy, args.policy_pin)
        integer(args.as_of_ns, policy["valid_from_ns"], MAX_NS)
        if args.action == "initialize":
            if args.expected_head != GENESIS or args.manifest or args.out or args.manifest_sha256:
                raise ValueError("inbox initialization arguments")
            initialize(args.journal, policy, args.policy_pin)
            head = GENESIS
        elif args.action == "append":
            if args.manifest is None or args.out is not None:
                raise ValueError("inbox append arguments")
            raw = _read(args.manifest, MAX_ROW, private=True)
            if hashlib.sha256(raw).hexdigest() != digest(args.manifest_sha256):
                raise ValueError("inbox manifest pin")
            head = append(args.journal, policy, args.policy_pin, args.expected_head,
                          _unique_json(raw), as_of_ns=args.as_of_ns)
        else:
            if args.out is None or args.manifest or args.manifest_sha256:
                raise ValueError("inbox report arguments")
            result = report(args.journal, policy, args.policy_pin, args.expected_head,
                            as_of_ns=args.as_of_ns)
            publish_private_artifact(args.out, canonical_json(result).encode(), limit=MAX_BYTES)
            head = args.expected_head
        print(canonical_json({"status": "INBOX_COMPLETE", "head": head,
                              "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"INBOX_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
