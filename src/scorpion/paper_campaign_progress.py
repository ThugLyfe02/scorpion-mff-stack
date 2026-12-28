"""Review a prospectively pinned campaign roster without dropping missing sessions."""
from __future__ import annotations

import argparse
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from .paper_artifact_io import publish_private_artifact
from .paper_release_checks import exact_revision, numeric, object_json, read_pinned
from .provenance import canonical_json
from .session_calendar import CalendarNotCovered, session_hours


def campaign_progress(
    *, manifest: Path, manifest_pin: str, evidence_dir: Path,
    index: Path, index_pin: str, as_of: datetime,
) -> dict[str, object]:
    plan = object_json(read_pinned(manifest, manifest_pin))
    receipts = object_json(read_pinned(index, index_pin))
    if (
        set(plan) != {"schema", "authority", "revision", "account_id",
                      "registered_at", "first_session", "last_session"}
        or plan["schema"] != "scorpion.paper-endurance-plan.v1"
        or plan["authority"] != "REVIEW_ONLY"
        or receipts.get("schema") != "scorpion.paper-endurance-index.v1"
        or receipts.get("manifest_sha256") != manifest_pin
        or set(receipts) != {"schema", "manifest_sha256", "sessions"}
    ):
        raise ValueError("campaign roster schema")
    revision = exact_revision(plan["revision"])
    account = plan["account_id"]
    if not isinstance(account, str) or not account or len(account) > 128:
        raise ValueError("campaign account scope")
    start = date.fromisoformat(plan["first_session"])
    end = date.fromisoformat(plan["last_session"])
    registered = datetime.fromisoformat(plan["registered_at"])
    if (
        as_of.tzinfo is None or registered.tzinfo is None
        or not 0 <= (end - start).days <= 370 or registered > as_of
    ):
        raise ValueError("campaign time scope")
    roster = {}
    for offset in range((end-start).days+1):
        session_day = start + timedelta(days=offset)
        hours = session_hours(session_day)
        if hours:
            roster[session_day.isoformat()] = hours
    if not 20 <= len(roster) <= 253 or registered >= next(iter(roster.values()))[0]:
        raise ValueError("campaign requires prospective 20-session minimum")
    pins = receipts["sessions"]
    if not isinstance(pins, dict) or not set(pins) <= set(roster):
        raise ValueError("campaign receipt outside roster")
    if len(set(pins.values())) != len(pins):
        raise ValueError("campaign duplicate receipt pin")
    rows: list[dict[str, Any]] = []
    sources: set[str] = set()
    heads: set[str] = set()
    round_trips = reconciled = missing = blocked = pending = 0
    for day, (_, closing) in roster.items():
        if day not in pins:
            status = "PENDING" if as_of < closing else "MISSING"
            pending += int(status == "PENDING")
            missing += int(status == "MISSING")
            rows.append({"session": day, "status": status})
            continue
        report = object_json(read_pinned(evidence_dir / (day + ".json"), pins[day]))
        if (
            report.get("schema") != "scorpion.paper-closeout-review.v1"
            or report.get("authority") != "REVIEW_ONLY"
            or report.get("revision") != revision or report.get("account_id") != account
            or report.get("session_date") != day or report.get("authorizes_orders") is not False
            or report.get("authorizes_live_orders") is not False
        ):
            raise ValueError("campaign closeout scope")
        captured = datetime.fromisoformat(report["captured_at"])
        reviewed = datetime.fromisoformat(report["reviewed_at"])
        if not closing <= captured <= reviewed <= as_of:
            raise ValueError("campaign closeout chronology")
        for field, used in (("capture_sha256", sources), ("ledger_head", heads)):
            value = report.get(field)
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
                raise ValueError("campaign source identity")
            if value in used:
                raise ValueError("campaign source replay")
            used.add(value)
        report_status = report.get("status")
        if not isinstance(report_status, str):
            raise ValueError("campaign invalid closeout status")
        status = report_status
        actual_blockers = report.get("blockers")
        buys = numeric(report.get("buy_quantity"))
        sells = numeric(report.get("sell_quantity"))
        orders = numeric(report.get("orders"))
        fills = numeric(report.get("fill_activities"))
        if status == "BLOCKED" and isinstance(actual_blockers, list) and actual_blockers:
            blocked += 1
        elif status in ("RECONCILED_ROUND_TRIP", "RECONCILED_NO_ROUND_TRIP"):
            round_trip = status == "RECONCILED_ROUND_TRIP"
            if (
                actual_blockers != [] or report.get("round_trip_observed") is not round_trip
                or buys != sells or round_trip != bool(buys and sells)
                or (round_trip and (orders < 2 or fills < 2))
                or report.get("certifies_profitability") is not False
            ):
                raise ValueError("campaign inconsistent closeout status")
            reconciled += 1
            round_trips += int(round_trip)
        else:
            raise ValueError("campaign unknown closeout status")
        rows.append({"session": day, "status": status, "receipt_sha256": pins[day]})
    status = (
        "BLOCKED" if blocked or missing else "IN_PROGRESS" if pending
        else "ENDURANCE_REVIEW_REQUIRED" if round_trips else "NO_ROUND_TRIP_EVIDENCE"
    )
    return {
        "schema": "scorpion.paper-endurance-progress.v1",
        "authority": "REVIEW_ONLY", "status": status, "revision": revision,
        "manifest_sha256": manifest_pin, "index_sha256": index_pin,
        "as_of": as_of, "sessions": rows, "expected": len(roster),
        "reconciled": reconciled, "missing": missing, "blocked": blocked,
        "pending": pending, "round_trip_sessions": round_trips,
        "prospective_registration_independently_verified": False,
        "certifies_profitability": False, "authorizes_orders": False,
        "authorizes_live_orders": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "index", "evidence-dir", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("manifest-pin", "index-pin"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    try:
        result = campaign_progress(
            manifest=args.manifest, manifest_pin=args.manifest_pin, index=args.index,
            index_pin=args.index_pin, evidence_dir=args.evidence_dir, as_of=datetime.now(UTC),
        )
        publish_private_artifact(args.out, canonical_json(result).encode())
    except (OSError, ValueError, TypeError, KeyError, CalendarNotCovered):
        print('{"status":"BLOCKED","reason":"invalid_or_missing_evidence","authorizes_orders":false}')
        return 1
    print(canonical_json(result))
    return int(result["status"] == "BLOCKED")


if __name__ == "__main__":
    raise SystemExit(main())
