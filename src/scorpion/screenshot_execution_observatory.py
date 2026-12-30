"""Read-only collision and execution-state observatory; no performance claims."""
from __future__ import annotations

from collections import Counter
from typing import Any

from .options_paper_ledger import OptionPaperLedger, validate_symbol
from .provenance import stable_hash


def report(ledger: OptionPaperLedger) -> dict[str, Any]:
    rows, commitment = ledger.execution_view()
    states: Counter[str] = Counter()
    roots: Counter[str] = Counter()
    root_calls: dict[str, set[str]] = {}
    count = 0
    observed_contracts = 0
    for row in rows:
        if row["action"] in ("ENTRY", "DIP", "REENTRY"):
            symbol = validate_symbol(str(row["symbol"]))
            root = symbol[:-15]
            qty = int(str(row["filled"] if row["state"] in
                          ("FILLED", "CANCELLED", "REJECTED", "EXPIRED") else row["qty"]))
            if qty > 0:
                # Gross historical/working purchase reservation, not net position or VaR.
                roots[root] += qty*(100*int(str(row["limit_cents"]))+int(str(row["fee_cents"])))
                root_calls.setdefault(root, set()).add(str(row["call_id"]))
        if "screenshot_binding" in row:
            count += 1
            states[str(row["state"])] += 1
            if row["broker_id"] is not None:
                observed_contracts += int(str(row["filled"]))
    result = {"schema": "scorpion.screenshot-execution-observatory.v1",
              "authority": "REVIEW_ONLY", "book_sha256": commitment,
              "screenshot_entries": count, "states": dict(sorted(states.items())),
              "broker_observed_filled_contracts": observed_contracts,
              "gross_purchase_reservations_cents_by_root": dict(sorted(roots.items())),
              "same_root_multi_call_collisions": sorted(
                  root for root, calls in root_calls.items() if len(calls) > 1),
              "net_portfolio_risk_verified": False, "actual_pnl_verified": False,
              "authorizes_orders": False, "authorizes_live_trading": False}
    return {**result, "report_sha256": stable_hash(result)}
