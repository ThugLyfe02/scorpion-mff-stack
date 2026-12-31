"""Compare independently collected native and connected-plugin paper observations.

Reports are review-only; no artifact establishes identity from balances or grants dispatch.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json

_MAX = 4 << 20
_MONEY = ("cash", "equity", "options_buying_power")
_FLAGS = ("status", "currency", "options_trading_level", "options_approved_level",
          "trading_blocked", "account_blocked", "trade_suspended_by_user")


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate input key")
        result[key] = value
    return result


def _load(path: Path, digest: str) -> dict[str, Any]:
    with path.open("rb") as handle:
        raw = handle.read(_MAX+1)
    if len(raw) > _MAX or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("resource bound or pin mismatch")
    result = json.loads(raw, object_pairs_hook=_pairs)
    if (not isinstance(result, dict)
            or set(result) != {"observed_at", "account", "orders", "positions"}):
        raise ValueError("invalid observation envelope")
    return result


def _money(value: object) -> Decimal:
    if not isinstance(value, str):
        raise ValueError("monetary field required")
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError("nonfinite amount")
    return result


def _accounts(account: dict[str, Any]) -> tuple[object, ...]:
    result = tuple(account[k] for k in _FLAGS)
    if (result[0:4] != ("ACTIVE", "USD", 3, 3)
            or any(type(x) is not int for x in result[2:4])
            or any(x is not False for x in result[4:])):
        raise ValueError("account not admitted")
    return (*result, *(_money(account[k]) for k in _MONEY))


def _roster(value: object, *, orders: bool) -> tuple[tuple[object, ...], ...]:
    if not isinstance(value, list) or len(value) >= 500:
        raise ValueError("unbounded or incomplete roster")
    rows = []
    ids: set[str] = set()
    for row in value:
        if not isinstance(row, dict):
            raise ValueError("invalid roster")
        key = row.get("id" if orders else "symbol")
        if not isinstance(key, str) or not key or key in ids:
            raise ValueError("duplicate or invalid identity")
        ids.add(key)
        if orders:
            fields = tuple(row[k] for k in ("client_order_id", "symbol", "side", "status"))
            if not all(isinstance(x, str) and x for x in fields):
                raise ValueError("invalid order")
            rows.append((key, *fields, _money(row["qty"]), _money(row["filled_qty"])))
        else:
            rows.append((key, row["side"], _money(row["qty"])))
    return tuple(sorted(rows))


def compare(native: dict[str, Any], plugin: dict[str, Any],
            *, now: datetime) -> dict[str, object]:
    blockers: list[str] = []
    checks: dict[str, bool] = {}
    try:
        captured = [datetime.fromisoformat(x["observed_at"].replace("Z", "+00:00"))
                    for x in (native, plugin)]
        checks["fresh_pair"] = (
            now.utcoffset() is not None and all(t.utcoffset() is not None for t in captured)
            and all(0 <= (now-t).total_seconds() <= 60 for t in captured)
            and abs((captured[0]-captured[1]).total_seconds()) <= 30
        )
    except Exception:
        checks["fresh_pair"] = False
    try:
        a, b = native["account"], plugin["account"]
        account_id = a.get("id")
        checks["identity_match"] = (isinstance(account_id, str) and bool(account_id)
                                    and account_id == b.get("id"))
        checks["account_fields_match"] = _accounts(a) == _accounts(b)
    except Exception:
        checks.setdefault("identity_match", False)
        checks["account_fields_match"] = False
    for field in ("orders", "positions"):
        try:
            checks[field+"_match"] = (
                _roster(native[field], orders=field=="orders")
                == _roster(plugin[field], orders=field=="orders")
            )
        except Exception:
            checks[field+"_match"] = False
    blockers.extend(k+"_unverified" for k, v in checks.items() if not v)
    return {"schema": "scorpion.paper-independent-observer.v1", "authority": "REVIEW_ONLY",
            "checks": checks, "blockers": blockers, "matched": not blockers,
            "authorizes_orders": False, "observed_at": now}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--native-sha256", required=True)
    parser.add_argument("--plugin", type=Path, required=True)
    parser.add_argument("--plugin-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = compare(_load(args.native, args.native_sha256),
                         _load(args.plugin, args.plugin_sha256), now=datetime.now(UTC))
        publish_private_artifact(args.out, canonical_json(report).encode())
        print(canonical_json(report))
        return int(bool(report["blockers"]))
    except Exception:
        print('{"status":"OBSERVER_REVIEW_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
