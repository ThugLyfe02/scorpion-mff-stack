"""Two-key paper broker evidence reconciliation; no order or account access.

Signed statements attest to what an operator-controlled collector observed, not
broker-native signatures. The two pinned keys must be held by separate collectors.
A matching statement is neither an activation gate nor proof of profitability.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import stat
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .ledger import Event, IntegrityError, Lake, Record, canonical, digest, utc
from .witness import key_id

SOURCE = "dual-collector-paper-reconciliation-v1"
SCHEMA = "scorpion.paper-execution-statement.v1"
AUTHORITY = {
    "execution_authority": False,
    "promotion_authority": False,
    "actual_order_authority": False,
}
MAX_ROWS = 100_000
MAX_BYTES = 32 * 1024 * 1024
MAX_CAPTURE_LAG = timedelta(minutes=5)
FIELDS = {
    "account_hash",
    "session_id",
    "start",
    "end",
    "captured",
    "complete",
    "orders",
    "fills",
    "opening",
    "closing",
}
ORDER_FIELDS = {"order_id", "instrument", "side", "quantity", "filled", "status"}
FILL_FIELDS = {"fill_id", "order_id", "instrument", "side", "quantity", "price", "occurred"}
POSITION_FIELDS = {"instrument", "quantity"}
ORDER_STATES = {"NEW", "PARTIAL", "FILLED", "CANCELED", "REJECTED", "EXPIRED"}
ID = re.compile(r"[A-Za-z0-9_.:@/-]{1,200}")
PRICE = re.compile(r"(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,10})?")


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise IntegrityError(reason)


def _id(value: Any) -> str:
    _require(isinstance(value, str) and bool(ID.fullmatch(value)), "invalid normalized identity")
    return str(value)


def _quantity(value: Any, *, signed: bool = False) -> int:
    _require(
        type(value) is int and (-(10**12) if signed else 0) <= value <= 10**12,
        "invalid integral quantity",
    )
    return int(value)


def _price(value: Any) -> str:
    _require(isinstance(value, str) and bool(PRICE.fullmatch(value)), "invalid exact decimal price")
    d = Decimal(value)
    _require(d > 0, "nonpositive fill price")
    return format(d.normalize(), "f")


def _time(value: Any) -> str:
    _require(isinstance(value, str), "timestamp must be text")
    return utc(value)


def _rows(value: Any, fields: set[str], identity: str) -> dict[str, dict[str, Any]]:
    _require(
        isinstance(value, list) and len(value) <= MAX_ROWS, "invalid or oversized statement rows"
    )
    out = {}
    for row in value:
        _require(isinstance(row, dict) and set(row) == fields, "invalid statement row schema")
        k = _id(row[identity])
        _require(k not in out, "duplicate statement row")
        out[k] = dict(row)
    return out


def normalize(payload: dict[str, Any]) -> dict[str, Any]:
    _require(set(payload) == FIELDS, "invalid statement payload schema")
    account = payload["account_hash"]
    _require(
        isinstance(account, str) and bool(re.fullmatch(r"[0-9a-f]{64}", account)),
        "account must be a pinned pseudonym hash",
    )
    _id(payload["session_id"])
    start, end, captured = (_time(payload[k]) for k in ("start", "end", "captured"))
    _require(
        start < end <= captured
        and datetime.fromisoformat(end) - datetime.fromisoformat(start) <= timedelta(days=1),
        "invalid statement time range",
    )
    _require(
        datetime.fromisoformat(captured) - datetime.fromisoformat(end) <= MAX_CAPTURE_LAG,
        "stale statement capture",
    )
    _require(type(payload["complete"]) is bool, "completeness assertion required")
    orders = _rows(payload["orders"], ORDER_FIELDS, "order_id")
    fills = _rows(payload["fills"], FILL_FIELDS, "fill_id")
    opening = _rows(payload["opening"], POSITION_FIELDS, "instrument")
    closing = _rows(payload["closing"], POSITION_FIELDS, "instrument")
    for r in orders.values():
        _id(r["instrument"])
        q, filled = _quantity(r["quantity"]), _quantity(r["filled"])
        _require(
            q > 0 and filled <= q and r["side"] in ("BUY", "SELL") and r["status"] in ORDER_STATES,
            "invalid order state",
        )
    for r in fills.values():
        _id(r["order_id"])
        _id(r["instrument"])
        _require(r["side"] in ("BUY", "SELL") and _quantity(r["quantity"]) > 0, "invalid fill state")
        r["price"] = _price(r["price"])
        r["occurred"] = _time(r["occurred"])
        _require(start <= r["occurred"] < end, "fill outside half-open statement interval")
    for r in (*opening.values(), *closing.values()):
        _quantity(r["quantity"], signed=True)
    return {
        **payload,
        "start": start,
        "end": end,
        "captured": captured,
        **{
            k: [rows[x] for x in sorted(rows)]
            for k, rows in (
                ("orders", orders),
                ("fills", fills),
                ("opening", opening),
                ("closing", closing),
            )
        },
    }


def sign_statement(role: str, payload: dict[str, Any], key: Ed25519PrivateKey) -> dict[str, Any]:
    _require(role in ("EXECUTION_JOURNAL", "BROKER_OBSERVER"), "invalid statement role")
    body = {
        "schema": SCHEMA,
        "environment": "PAPER",
        "role": role,
        "signer": key_id(key.public_key()),
        "payload": normalize(payload),
    }
    return {**body, "signature": key.sign(canonical(body).encode()).hex()}


def verify_statement(message: dict[str, Any], role: str, public: Ed25519PublicKey) -> dict[str, Any]:
    _require(
        set(message) == {"schema", "environment", "role", "signer", "payload", "signature"}
        and message["schema"] == SCHEMA
        and message["environment"] == "PAPER"
        and message["role"] == role
        and message["signer"] == key_id(public),
        "statement identity mismatch",
    )
    sig = message["signature"]
    _require(
        isinstance(sig, str) and bool(re.fullmatch(r"[0-9a-f]{128}", sig)), "invalid signature format"
    )
    try:
        public.verify(
            bytes.fromhex(sig),
            canonical({k: v for k, v in message.items() if k != "signature"}).encode(),
        )
    except InvalidSignature as exc:
        raise IntegrityError("invalid paper collector signature") from exc
    p = normalize(message["payload"])
    _require(p == message["payload"], "statement not canonical")
    return p


def _internal(p: dict[str, Any], findings: Counter[str]) -> None:
    orders = {r["order_id"]: r for r in p["orders"]}
    filled: Counter[str] = Counter()
    changes: Counter[str] = Counter({r["instrument"]: r["quantity"] for r in p["opening"]})
    for fill in p["fills"]:
        order = orders.get(fill["order_id"])
        if order is None:
            findings["ORPHAN_FILL"] += 1
        elif any(order[k] != fill[k] for k in ("instrument", "side")):
            findings["FILL_ORDER_IDENTITY"] += 1
        filled[fill["order_id"]] += fill["quantity"]
        changes[fill["instrument"]] += fill["quantity"] * (1 if fill["side"] == "BUY" else -1)
    for order in orders.values():
        amount = filled[order["order_id"]]
        if order["filled"] != amount:
            findings["ORDER_FILL_QUANTITY"] += 1
        if (order["status"] == "FILLED") != (amount == order["quantity"]):
            findings["ORDER_TERMINAL_INCONSISTENCY"] += 1
        if order["status"] == "PARTIAL" and not 0 < amount < order["quantity"]:
            findings["PARTIAL_STATE_INCONSISTENCY"] += 1
        if order["status"] in ("NEW", "REJECTED") and amount:
            findings["UNEXPECTED_FILL_FOR_STATE"] += 1
    closing = {r["instrument"]: r["quantity"] for r in p["closing"]}
    for instrument in changes.keys() | closing.keys():
        if changes[instrument] != closing.get(instrument, 0):
            findings["POSITION_CONSERVATION"] += 1


def reconcile(
    local: dict[str, Any],
    broker: dict[str, Any],
    local_key: Ed25519PublicKey,
    broker_key: Ed25519PublicKey,
    *,
    account_hash: str,
) -> dict[str, Any]:
    _require(
        not hmac.compare_digest(key_id(local_key), key_id(broker_key)),
        "independent collector keys required",
    )
    a = verify_statement(local, "EXECUTION_JOURNAL", local_key)
    b = verify_statement(broker, "BROKER_OBSERVER", broker_key)
    for k in ("account_hash", "session_id", "start", "end"):
        _require(a[k] == b[k], "collector statement window or account mismatch")
    _require(a["account_hash"] == account_hash, "unpinned account")
    findings: Counter[str] = Counter()
    for prefix, p in (("LOCAL", a), ("BROKER", b)):
        internal: Counter[str] = Counter()
        _internal(p, internal)
        findings.update({prefix + "_" + k: v for k, v in internal.items()})
        if not p["complete"]:
            findings[prefix + "_INCOMPLETE_CAPTURE"] += 1
    for label, key in (
        ("orders", "order_id"),
        ("fills", "fill_id"),
        ("opening", "instrument"),
        ("closing", "instrument"),
    ):
        x, y = ({r[key]: r for r in p[label]} for p in (a, b))
        for k in x.keys() | y.keys():
            if x.get(k) != y.get(k):
                findings[label.upper() + "_MISMATCH"] += 1
    supported = len(a["orders"]) + len(a["fills"]) + len(a["opening"]) + len(a["closing"])
    status = (
        "RECONCILIATION_REVIEW"
        if findings
        else "MATCHED_PAPER_STATEMENTS"
        if supported
        else "MATCHED_EMPTY_STATEMENTS"
    )
    return {
        "schema": "scorpion.paper-reconciliation.v1",
        "account_hash": account_hash,
        "session_id": a["session_id"],
        "interval": [a["start"], a["end"]],
        "capture_cutoff": max(a["captured"], b["captured"]),
        "collector_keys": [key_id(local_key), key_id(broker_key)],
        "statement_hashes": [digest(local), digest(broker)],
        "status": status,
        "findings": dict(sorted(findings.items())),
        "failure_signatures": [digest([SCHEMA, key]) for key in sorted(findings)],
        "counts": {
            label: [len(a[label]), len(b[label])]
            for label in ("orders", "fills", "opening", "closing")
        },
        "collector_attested_not_broker_signed": True,
        "broker_authentication_verified": False,
        "production_ready": False,
        **AUTHORITY,
    }


def admit(
    lake: Lake,
    local: dict[str, Any],
    broker: dict[str, Any],
    local_key: Ed25519PublicKey,
    broker_key: Ed25519PublicKey,
    *,
    account_hash: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    lake.verify()
    result = reconcile(local, broker, local_key, broker_key, account_hash=account_hash)
    stamp = utc(now or datetime.now(UTC))
    _require(result["capture_cutoff"] <= stamp, "future collector observation")
    source_id = digest([account_hash, result["session_id"], result["interval"]])
    # Signed payloads persist for replay; never publish raw identities in evidence-room.
    with lake.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT * FROM compound_events WHERE source=? AND source_id=?", (SOURCE, source_id)
        ).fetchone()
        existing = Lake._record(old) if old else None
        prior = [
            Lake._record(r)
            for r in db.execute(
                "SELECT * FROM compound_events WHERE source=? AND subject=? ORDER BY seq",
                (SOURCE, account_hash),
            )
            if existing is None or r["seq"] < existing.seq
        ]
        for r in prior:
            p = r.body["payload"]
            _require(
                p["collector_keys"] == result["collector_keys"],
                "collector key rotation requires explicit new account epoch",
            )
            _require(
                p["interval"][1] <= result["interval"][0], "overlapping or reordered reconciliations"
            )
        continuity = (
            "FIRST_WINDOW"
            if not prior
            else "CONTIGUOUS"
            if prior[-1].body["payload"]["interval"][1] == result["interval"][0]
            else "CAPTURE_GAP"
        )
        findings = Counter(result["findings"])
        for i, statement in enumerate((local, broker)):
            name = ("LOCAL", "BROKER")[i]
            current_fills = {r["fill_id"] for r in statement["payload"]["fills"]}
            past_fills = {
                fill["fill_id"]
                for old_record in prior
                for fill in old_record.body["payload"]["statements"][i]["payload"]["fills"]
            }
            if duplicate := current_fills & past_fills:
                findings[name + "_REUSED_FILL_ID"] += len(duplicate)
            if continuity == "CONTIGUOUS":
                before = {
                    r["instrument"]: r["quantity"]
                    for r in prior[-1].body["payload"]["statements"][i]["payload"]["closing"]
                    if r["quantity"]
                }
                after = {
                    r["instrument"]: r["quantity"]
                    for r in statement["payload"]["opening"]
                    if r["quantity"]
                }
                if before != after:
                    findings[name + "_BOUNDARY_POSITION_MISMATCH"] += 1
        if findings:
            result.update(
                status="RECONCILIATION_REVIEW",
                findings=dict(sorted(findings.items())),
                failure_signatures=[digest([SCHEMA, key]) for key in sorted(findings)],
            )
        result["continuity"] = continuity
        payload = {**result, "statements": [local, broker]}
        if existing is not None:
            _require(existing.body["payload"] == payload, "immutable paper statement revision")
            return {"audit_id": existing.event_id, **result}
        eid = Lake._insert(
            db,
            Event(
                "RESEARCH",
                SOURCE,
                source_id,
                account_hash,
                result["capture_cutoff"],
                result["capture_cutoff"],
                "OBSERVED",
                payload,
            ).body(),
            stamp,
        )
        db.commit()
    return {"audit_id": eid, **result}


def inventory(records: list[Record]) -> dict[str, Any]:
    statuses: Counter[str] = Counter()
    failures: Counter[str] = Counter()
    continuity: Counter[str] = Counter()
    for r in records:
        p = r.body["payload"]
        _require(all(p.get(k) is v for k, v in AUTHORITY.items()), "broker audit authority mismatch")
        _require(
            [digest(s) for s in p["statements"]] == p["statement_hashes"],
            "statement commitment changed",
        )
        statuses[p["status"]] += 1
        failures.update(p["findings"])
        continuity[p["continuity"]] += 1
    return {
        "windows": len(records),
        "statuses": dict(statuses),
        "findings": dict(failures),
        "continuity": dict(continuity),
        **AUTHORITY,
    }


def read_statement(path: Path) -> dict[str, Any]:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise IntegrityError("unsafe or oversized paper statement")
        raw = file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise IntegrityError("oversized paper statement")
        value = json.loads(raw)
    _require(isinstance(value, dict), "invalid statement")
    return dict(value)
