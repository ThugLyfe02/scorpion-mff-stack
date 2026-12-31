"""Exact screenshot-to-broker review handoff and optional paper reservation.

The existing independent options dispatcher owns all execution authority.
Optional reservation writes the existing ledger; this never approves or submits an order.
"""
from __future__ import annotations

import argparse
import os
import re
import time
from collections.abc import Callable
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import institutional_integrity as integrity
from .config import MARKET_TZ
from .institutional_asset_journal import _scan
from .institutional_filings import MAX_NS
from .market_asset_memory import _connect
from .market_intelligence_assets import digest, integer
from .options_paper_ledger import Intent, OptionPaperLedger, validate_symbol
from .options_paper_probe import OptionsPaperProbe
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash
from .screenshot_quote_guard import QuoteReceipt, validate_refresh
from .screenshot_trade_intelligence import _timestamp

SCALE = 10**6


def occ(contract_key: str) -> str:
    parts = contract_key.split("|")
    if len(parts) != 4:
        raise ValueError("invalid screenshot contract key")
    root, side, strike_text, expiry_text = parts
    if (not re.fullmatch(r"[A-Z]{1,6}", root) or side not in ("CALL", "PUT")
            or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,3})?", strike_text)
            or not re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}", expiry_text)):
        raise ValueError("unsupported standard option")
    expiry = date.fromisoformat(expiry_text)
    strike = int(Decimal(strike_text)*1000)
    if not 0 < strike <= 99_999_999:
        raise ValueError("OCC strike bound")
    return validate_symbol(f"{root}{expiry:%y%m%d}{side[0]}{strike:08d}")


def prepare_review(
    path: Path, expected_head: str, evidence_sha256: str, *, probe: OptionsPaperProbe,
    pinned_account: str, max_fee_cents_per_contract: int,
    clock_ns: Callable[[], int] = time.time_ns,
    ledger: OptionPaperLedger | None = None,
    quote_reader: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve a committed, fresh external screenshot to exact broker economics.

    Independently re-read account and deliverable metadata. The external head
    lease must be checked again by any downstream operator; this report is
    deliberately not a permit. Optional reservation is bounded paper exposure only.
    """
    digest(expected_head)
    pin = digest(evidence_sha256)
    fee = integer(max_fee_cents_per_contract, 0, 1000)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        _, _, registry = _scan(db, expected_head)
    start = integer(clock_ns(), registry.last_clock, MAX_NS)
    policy = registry.screenshot_policy
    row = registry.screenshot_results.get(pin)
    if (policy is None or policy["data_class"] != "DECLARED_EXTERNAL_PAPER"
            or row is None or row["candidate"] is None):
        raise ValueError("external screenshot candidate required")
    candidate = row["candidate"]
    blocked = integrity.blocked(registry)
    source_deadline = min(policy["expires_ns"], row["source_ns"]+policy["max_source_age_ns"])
    if (pin in blocked or candidate["intent_id"] in blocked or start >= source_deadline
            or (quote_reader is None and start >= candidate["expires_ns"])):
        raise ValueError("screenshot stale or quarantined")
    symbol = occ(candidate["contract_key"])
    # No rounding up through the screenshot limit; unsupported precision abstains.
    premium, remainder = divmod(candidate["limit_microusd"], SCALE//100)
    if remainder or premium <= 0:
        raise ValueError("premium is not an exact cent")
    when = _timestamp(start).astimezone(MARKET_TZ).date()
    account = probe.account()
    if account.account_id != pinned_account:
        raise ValueError("broker account pin mismatch")
    contract = probe.contract(symbol, when)
    root, side, strike, expiry = candidate["contract_key"].split("|")
    if (contract.symbol, contract.underlying, contract.side, contract.strike, contract.expiry) != (
            symbol, root, side.lower(), Decimal(strike), date.fromisoformat(expiry)):
        raise ValueError("broker contract mismatch")
    now = integer(clock_ns(), start, MAX_NS)
    receipt: QuoteReceipt | None = None
    if quote_reader is not None:
        envelope = quote_reader()
        now = integer(clock_ns(), now, MAX_NS)
        receipt = validate_refresh(
            policy, row, envelope, clock_ns=now, limit_microusd=candidate["limit_microusd"],
            minimum_size=1, excluded_quotes=set(registry.screenshot_quotes) | blocked,
            after_ns=row["as_of_ns"],
        )
    expires_ns = candidate["expires_ns"] if receipt is None else receipt.expires_ns
    if now >= expires_ns:
        raise ValueError("screenshot expired during broker verification")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        _scan(db, expected_head)  # fail closed if a concurrent quarantine or append won the CAS
    equity_cents = int(account.equity*100)
    buying_power_cents = int(account.buying_power*100)
    initial_cap = equity_cents*2//100*30//100
    unit_cost = premium*100+fee
    qty = min(candidate["quantity"], initial_cap//unit_cost,
              buying_power_cents//unit_cost, policy["max_debit_microusd"]//(unit_cost*10_000))
    if receipt is not None:
        qty = min(qty, receipt.ask_size)
    if qty <= 0:
        raise ValueError("no bounded initial allocation")
    # Same message generation anchor as the existing text-call entry bridge.
    # A separate operator must bind the existing ledger and approval to this draft.
    intent = Intent("entry-"+row["message_id"], candidate["intent_id"], "ENTRY",
                    qty, premium, fee)
    result = {"schema": "scorpion.screenshot-broker-review.v1", "authority": "REVIEW_ONLY",
              "journal_head": expected_head, "evidence_sha256": pin,
              "as_of_ns": now, "expires_ns": expires_ns,
              "account_sha256": stable_hash(pinned_account),
              "account_evidence_sha256": digest(account.evidence_sha256),
              "contract_evidence_sha256": digest(contract.evidence_sha256),
              "symbol": symbol, "side": "BUY_TO_OPEN", "quantity": qty,
              "limit_cents": premium, "max_fee_cents_per_contract": fee,
              "max_debit_cents": qty*unit_cost, "call_id": intent.call_id,
              "source_event": intent.event_id, "client_id": intent.identity,
              "status": "REQUIRES_INDEPENDENT_REVIEW_AND_RESERVATION",
              "portfolio_reservation_verified": False, "expected_alpha_verified": False,
              "authorizes_orders": False, "authorizes_live_trading": False}
    if receipt is not None:
        result["reservation_quote"] = receipt.journal_record()
    report = {**result, "report_sha256": stable_hash(result)}
    if ledger is None:
        return report
    if ledger.account != pinned_account or ledger.path.resolve() == path.resolve():
        raise ValueError("separate pinned paper ledger required")
    # Revalidate the institutional head under a write lock before reserving.
    # Shared journal -> order ledger is the sole lock ordering.
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _scan(db, expected_head)
        if integer(clock_ns(), now, MAX_NS) >= expires_ns:
            raise ValueError("candidate expired before reservation")
        client_id = ledger.prepare_screenshot(
            intent, symbol=symbol, equity_cents=equity_cents,
            evidence_sha256=pin, journal_head=expected_head,
            review_sha256=report["report_sha256"],
            source_deadline_ns=source_deadline,
            quote_receipt=receipt.journal_record() if receipt else None,
        )
    reservation = {"schema": "scorpion.screenshot-paper-reservation.v1",
                   "authority": "REVIEW_ONLY", "review": report, "client_id": client_id,
                   "portfolio_reservation_verified": True, "authorizes_orders": False,
                   "authorizes_live_trading": False}
    return {**reservation, "report_sha256": stable_hash(reservation)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-fee-cents", type=int, required=True)
    parser.add_argument("--reserve-ledger", type=Path)
    parser.add_argument("--portfolio-cap-cents", type=int)
    parser.add_argument("--refresh-quote", type=Path)
    args = parser.parse_args()
    account = os.environ.get("SCORPION_OPTIONS_ALPACA_PAPER_ACCOUNT", "")
    if not account:
        parser.error("dedicated paper account pin required in environment")
    try:
        ledger = None
        if args.reserve_ledger is not None:
            from .options_paper_operator import _existing_private
            from .paper_storage_safety import require_paper_storage_runtime

            _existing_private(args.reserve_ledger)
            require_paper_storage_runtime()
            if args.portfolio_cap_cents is None:
                raise ValueError("pinned portfolio cap required")
            ledger = OptionPaperLedger(args.reserve_ledger, account, args.portfolio_cap_cents)
        elif args.portfolio_cap_cents is not None:
            raise ValueError("portfolio cap without ledger")
        quote_reader = None
        if args.refresh_quote is not None:
            from .options_paper_operator import _private_json

            quote_path = args.refresh_quote

            def read_quote() -> dict[str, Any]:
                data = _private_json(quote_path)
                if not isinstance(data, dict):
                    raise ValueError("signed refresh quote required")
                return data

            quote_reader = read_quote
        report = prepare_review(
            args.journal, args.head, args.evidence, probe=OptionsPaperProbe(account),
            pinned_account=account, max_fee_cents_per_contract=args.max_fee_cents, ledger=ledger,
            quote_reader=quote_reader,
        )
        publish_private_artifact(args.output, canonical_json(report).encode())
    except (ValueError, OSError):
        # Never emit account IDs, response bodies, credentials or image text.
        parser.exit(1, "screenshot broker review refused; no order submitted\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


