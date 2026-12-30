"""Private, transactional research campaign registry with external head pins.

Stores only commitments, not broker credentials or raw observations. One
registry detects duplicate campaigns/orders and refuses terminal rewrites.
A separately retained head is mandatory; no global uniqueness claim.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import stat
import sys
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import mkstemp
from typing import Any, Literal, cast

from . import hive_campaign_authority as auth
from . import hive_fill_truth as truth
from .hive_fastlane_bundle import canonical, digest, read_report

MAX_CAMPAIGNS = 256
MAX_ENTRIES = MAX_CAMPAIGNS * 2
MAX_CLAIMS = 16_384
MAX_ROW_BYTES = 512 * 1024
COMMON = {"schema", "kind", "campaign_id", "policy_sha256", "plan_sha256",
          "enrollment_sha256", "enrollment_record_sha256", "data_class"}
ENROLL_FIELDS = COMMON | {"order_claims", "review_as_of_ns"}
CLOSE_FIELDS = COMMON | {"review_sha256", "disposition", "review_as_of_ns"}


def _hex(value: object) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(
        c not in "0123456789abcdef" for c in value
    ):
        raise ValueError("invalid registry pin")
    return value


def _clock(value: object) -> int:
    if type(value) is not int or not 1 <= value <= truth.MAX_NS:
        raise ValueError("invalid review clock")
    return value


@dataclass(frozen=True, slots=True)
class Scope:
    namespace_sha256: str
    data_class: Literal["SYNTHETIC", "DECLARED_PAPER"]

    def __post_init__(self) -> None:
        _hex(self.namespace_sha256)
        if self.data_class not in ("SYNTHETIC", "DECLARED_PAPER"):
            raise ValueError("invalid registry data class")

    @property
    def genesis(self) -> str:
        return digest(["hive-campaign-registry-genesis-v1", asdict(self)])


def _private_parent(path: Path) -> None:
    info = path.parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("registry parent must be a private owner-only directory")


def _connect(path: Path) -> sqlite3.Connection:
    _private_parent(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("registry must be owner-only regular file")
    conn = sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True, timeout=5)
    try:
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA trusted_schema=OFF")
        return conn
    except BaseException:
        conn.close()
        raise


def initialize(path: Path, scope: Scope) -> str:
    """Create once; fail if an existing file or symlink occupies the path."""
    _private_parent(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(_connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE registry_meta (scope BLOB NOT NULL)")
        conn.execute("INSERT INTO registry_meta VALUES (?)", (canonical(asdict(scope)),))
        conn.execute(
            "CREATE TABLE registry_entries (seq INTEGER PRIMARY KEY, parent TEXT NOT NULL, "
            "head TEXT UNIQUE NOT NULL, payload BLOB NOT NULL)",
        )
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return scope.genesis


@dataclass(slots=True)
class State:
    head: str
    count: int
    enrollments: dict[str, dict[str, object]]
    closures: dict[str, dict[str, object]]
    plans: set[str]
    claims: set[str]


def _campaign(value: object) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= 64
            or not value.isascii() or not value.isalnum()):
        raise ValueError("invalid campaign identity")
    return value


def _decode(raw: bytes, scope: Scope) -> dict[str, object]:
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_ROW_BYTES:
        raise ValueError("registry row byte bound")
    row = json.loads(raw)
    if not isinstance(row, dict) or canonical(row) != raw:
        raise ValueError("noncanonical registry row")
    if row.get("schema") != "hive-campaign-registry-entry-v1" or (
        row.get("data_class") != scope.data_class
    ):
        raise ValueError("registry row scope")
    kind = row.get("kind")
    if (kind not in ("ENROLL", "CLOSE")
            or set(row) != (ENROLL_FIELDS if kind == "ENROLL" else CLOSE_FIELDS)):
        raise ValueError("unknown registry row fields")
    _campaign(row["campaign_id"])
    _clock(row["review_as_of_ns"])
    for name in ("policy_sha256", "plan_sha256", "enrollment_sha256",
                 "enrollment_record_sha256"):
        _hex(row[name])
    if kind == "ENROLL":
        claims = row["order_claims"]
        if not isinstance(claims, list) or not 1 <= len(claims) <= truth.MAX_ROWS:
            raise ValueError("order claim bound")
        validated = [_hex(c) for c in claims]
        if validated != sorted(set(validated)):
            raise ValueError("noncanonical or duplicate order claims")
    else:
        _hex(row["review_sha256"])
        if row["disposition"] not in ("SIGNED_DECLARED_FILL_REVIEW", "FILL_REVIEW_REFUSED"):
            raise ValueError("invalid closure disposition")
    return cast(dict[str, object], row)


def _link(parent: str, seq: int, row: dict[str, object]) -> str:
    return digest(["hive-campaign-registry-link-v1", parent, seq, row])


def _consume(state: State, row: dict[str, object]) -> None:
    campaign = _campaign(row["campaign_id"])
    if row["kind"] == "ENROLL":
        plan = _hex(row["plan_sha256"])
        claims = set(cast(list[str], row["order_claims"]))
        if (campaign in state.enrollments or plan in state.plans
                or claims & state.claims):
            raise ValueError("duplicate or overlapping enrollment")
        if (len(state.enrollments) >= MAX_CAMPAIGNS
                or len(state.claims) + len(claims) > MAX_CLAIMS):
            raise ValueError("registry capacity reached")
        state.enrollments[campaign] = row
        state.plans.add(plan)
        state.claims.update(claims)
    else:
        prior = state.enrollments.get(campaign)
        if prior is None or campaign in state.closures:
            raise ValueError("missing enrollment or already closed")
        if any(row[k] != prior[k] for k in (
            "policy_sha256", "plan_sha256", "enrollment_sha256", "enrollment_record_sha256",
        )) or _clock(row["review_as_of_ns"]) < _clock(prior["review_as_of_ns"]):
            raise ValueError("closure does not bind enrollment")
        state.closures[campaign] = row


def _scan(conn: sqlite3.Connection, scope: Scope, expected: str) -> State:
    _hex(expected)
    meta = conn.execute(
        "SELECT CASE WHEN length(scope)<=1024 THEN scope ELSE NULL END FROM registry_meta LIMIT 2",
    ).fetchall()
    if meta != [(canonical(asdict(scope)),)]:
        raise ValueError("registry scope mismatch")
    state = State(scope.genesis, 0, {}, {}, set(), set())
    for seq, parent, head, raw in conn.execute(
        "SELECT seq,parent,head,CASE WHEN length(payload)<=? THEN payload ELSE NULL END "
        "FROM registry_entries ORDER BY seq LIMIT ?",
        (MAX_ROW_BYTES, MAX_ENTRIES + 1),
    ):
        if state.count >= MAX_ENTRIES or seq != state.count + 1 or parent != state.head:
            raise ValueError("registry sequence mismatch")
        row = _decode(raw, scope)
        if head != _link(state.head, seq, row):
            raise ValueError("registry chain mismatch")
        _consume(state, row)
        state.count = seq
        state.head = head
    if state.head != expected:
        raise ValueError("independently retained head mismatch")
    return state


def _append(conn: sqlite3.Connection, scope: Scope, state: State,
            payload: dict[str, object]) -> str:
    if state.count >= MAX_ENTRIES:
        raise ValueError("registry capacity reached")
    raw = canonical(payload)
    row = _decode(raw, scope)
    _consume(state, row)
    seq = state.count + 1
    head = _link(state.head, seq, row)
    conn.execute("INSERT INTO registry_entries VALUES (?,?,?,?)", (seq, state.head, head, raw))
    return head


def _scope_check(scope: Scope, policy: auth.Policy) -> None:
    if scope.data_class != policy.data_class:
        raise ValueError("synthetic and declared paper campaigns require separate registries")


def enroll(path: Path, scope: Scope, expected_head: str,
           policy: auth.Policy, trusted_policy: str, plan: truth.Plan,
           owner: dict[str, object], witness: dict[str, object],
           *, as_of_ns: int) -> dict[str, object]:
    _scope_check(scope, policy)
    receipt = auth.enrollment_review(policy, trusted_policy, plan, owner, witness,
                                     as_of_ns=as_of_ns)
    record_pin = digest(receipt)
    claims = sorted(digest(["hive-order-claim-v1", plan.account_pin, i.order_id])
                    for i in plan.intents)
    row = {
        "schema": "hive-campaign-registry-entry-v1", "kind": "ENROLL",
        "campaign_id": policy.campaign_id, "data_class": policy.data_class,
        "policy_sha256": trusted_policy, "plan_sha256": plan.pin,
        "enrollment_sha256": receipt["enrollment_sha256"], "enrollment_record_sha256": record_pin,
        "review_as_of_ns": as_of_ns, "order_claims": claims,
    }
    with closing(_connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        state = _scan(conn, scope, expected_head)
        head = _append(conn, scope, state, row)
    return {"head": head, "enrollment_record_sha256": record_pin,
            "enrollment_record": receipt, "authorizes_orders": False}


def close(path: Path, scope: Scope, expected_head: str,
          policy: auth.Policy, trusted_policy: str, plan: truth.Plan,
          owner: dict[str, object], witness: dict[str, object],
          enrollment_record: dict[str, object], native: truth.Observation,
          native_envelope: dict[str, object], independent: truth.Observation,
          independent_envelope: dict[str, object], *, as_of_ns: int) -> dict[str, object]:
    """Record verified favorable OR refused economic review once, never overwrite."""
    _scope_check(scope, policy)
    with closing(_connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        state = _scan(conn, scope, expected_head)
        prior = state.enrollments.get(policy.campaign_id)
        if prior is None or policy.campaign_id in state.closures:
            raise ValueError("missing enrollment or already closed")
        report = auth.qualify(
            policy, trusted_policy, plan, owner, witness, _hex(prior["enrollment_sha256"]),
            enrollment_record, _hex(prior["enrollment_record_sha256"]),
            native, native_envelope, independent, independent_envelope, as_of_ns=as_of_ns,
        )
        row = {
            "schema": "hive-campaign-registry-entry-v1", "kind": "CLOSE",
            "campaign_id": policy.campaign_id, "data_class": policy.data_class,
            "policy_sha256": trusted_policy, "plan_sha256": plan.pin,
            "enrollment_sha256": prior["enrollment_sha256"],
            "enrollment_record_sha256": prior["enrollment_record_sha256"],
            "review_sha256": digest(report), "disposition": report["disposition"],
            "review_as_of_ns": as_of_ns,
        }
        head = _append(conn, scope, state, row)
    return {"head": head, "review": report, "review_sha256": digest(report),
            "authorizes_orders": False}


def audit(path: Path, scope: Scope, expected_head: str) -> dict[str, object]:
    with closing(_connect(path)) as conn, conn:
        conn.execute("BEGIN")
        state = _scan(conn, scope, expected_head)
    closed = len(state.closures)
    refused = sum(r["disposition"] == "FILL_REVIEW_REFUSED" for r in state.closures.values())
    return {
        "schema": "hive-campaign-registry-audit-v1", "authority": "RESEARCH_REVIEW_ONLY",
        "head": state.head, "entries": state.count, "enrolled": len(state.enrollments),
        "closed": closed, "unclosed": len(state.enrollments) - closed,
        "refused": refused, "signed_declared_fill_reviews": closed - refused,
        "unique_order_claims": len(state.claims), "integrity_verified": True,
        "raw_evidence_replayed": False, "global_uniqueness_verified": False,
        "externally_timestamped": False, "authorizes_orders": False,
    }


def _retained(directory: Path, expected: str) -> dict[str, object]:
    path = directory / (_hex(expected) + ".json")
    _private_parent(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("retained receipt must be owner-only regular file")
    if not 0 < info.st_size <= MAX_ROW_BYTES:
        raise ValueError("retained receipt size bound")
    payload = read_report(path)
    if digest(payload) != expected:
        raise ValueError("retained receipt pin mismatch")
    return payload


def retain(directory: Path, payload: dict[str, object], expected: str) -> Path:
    """Publish complete canonical bytes using no-replace, same-directory hard link."""
    path = directory / (_hex(expected) + ".json")
    _private_parent(path)
    raw = canonical(payload)
    if len(raw) > MAX_ROW_BYTES or digest(payload) != expected:
        raise ValueError("retained receipt bound or pin mismatch")
    fd, name = mkstemp(prefix=".campaign-receipt-", dir=directory)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            if handle.write(raw) != len(raw):
                raise OSError("short receipt write")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temp, path, follow_symlinks=False)
        except FileExistsError:
            _retained(directory, expected)
        dirfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    finally:
        temp.unlink(missing_ok=True)
    return path


def audit_artifacts(path: Path, scope: Scope, expected_head: str,
                    directory: Path) -> dict[str, object]:
    """Audit every committed receipt, not merely hash-chain metadata."""
    with closing(_connect(path)) as conn, conn:
        conn.execute("BEGIN")
        state = _scan(conn, scope, expected_head)
    for entry in state.enrollments.values():
        receipt = _retained(directory, _hex(entry["enrollment_record_sha256"]))
        if (receipt.get("schema") != "hive-campaign-enrollment-review-v1"
                or receipt.get("authorizes_orders") is not False
                or any(receipt.get(k) != entry[k] for k in (
                    "policy_sha256", "plan_sha256", "enrollment_sha256", "review_as_of_ns",
                ))):
            raise ValueError("retained enrollment receipt binding")
    for entry in state.closures.values():
        report = _retained(directory, _hex(entry["review_sha256"]))
        if (report.get("schema") != "hive-campaign-authority-review-v1"
                or any(report.get(k) is not False for k in (
                    "authorizes_orders", "authorizes_training", "authorizes_deployment",
                ))
                or any(report.get(k) != entry[k] for k in (
                    "policy_sha256", "plan_sha256", "enrollment_sha256",
                    "enrollment_record_sha256", "disposition", "review_as_of_ns",
                ))):
            raise ValueError("retained closure receipt binding")
    return {
        "schema": "hive-campaign-retention-audit-v1", "head": expected_head,
        "enrollment_receipts": len(state.enrollments), "closure_receipts": len(state.closures),
        "complete_retained_receipt_roster": True, "raw_evidence_replayed": False,
        "external_storage_verified": False, "authorizes_orders": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("init", "audit", "enroll", "close"):
        p = sub.add_parser(command)
        p.add_argument("--registry", type=Path, required=True)
        p.add_argument("--scope", type=Path, required=True)
        if command != "init":
            p.add_argument("--head", required=True)
        if command == "audit":
            p.add_argument("--artifacts", type=Path)
        if command in ("enroll", "close"):
            for field in ("policy", "plan", "owner", "witness"):
                p.add_argument("--" + field, type=Path, required=True)
            p.add_argument("--policy-pin", required=True)
            p.add_argument("--as-of-ns", type=int, required=True)
        if command == "close":
            for field in ("enrollment-record", "native", "native-envelope",
                          "independent", "independent-envelope"):
                p.add_argument("--" + field, type=Path, required=True)
    retention = sub.add_parser("retain")
    retention.add_argument("--directory", type=Path, required=True)
    retention.add_argument("--artifact", type=Path, required=True)
    retention.add_argument("--artifact-pin", required=True)
    args = parser.parse_args()
    try:
        if args.command == "retain":
            retained = retain(args.directory, read_report(args.artifact), args.artifact_pin)
            print(json.dumps({"retained_sha256": retained.stem, "authorizes_orders": False}))
            return
        scope = Scope(**cast(dict[str, Any], read_report(args.scope)))
        result: dict[str, object]
        if args.command == "init":
            result = {"head": initialize(args.registry, scope)}
        elif args.command == "audit":
            result = audit(args.registry, scope, args.head)
            if args.artifacts is not None:
                result["retention"] = audit_artifacts(
                    args.registry, scope, args.head, args.artifacts,
                )
        else:
            policy = auth.Policy(**cast(dict[str, Any], read_report(args.policy)))
            plan = truth.load_plan(args.plan)
            owner, witness = read_report(args.owner), read_report(args.witness)
            if args.command == "enroll":
                result = enroll(args.registry, scope, args.head, policy, args.policy_pin,
                                plan, owner, witness, as_of_ns=args.as_of_ns)
            else:
                result = close(args.registry, scope, args.head, policy, args.policy_pin, plan,
                               owner, witness, read_report(args.enrollment_record),
                               truth.load_observation(args.native), read_report(args.native_envelope),
                               truth.load_observation(args.independent),
                               read_report(args.independent_envelope), as_of_ns=args.as_of_ns)
        print(json.dumps(result, sort_keys=True))
    except (ValueError, TypeError, KeyError, OSError, RecursionError, sqlite3.Error):
        print("CAMPAIGN_REGISTRY_REFUSED", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
